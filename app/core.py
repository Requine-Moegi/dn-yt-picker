"""Core logic for dn-yt-picker: import, search scoring, download, tagging, layout."""
from __future__ import annotations

import csv
import io
import json
import os
import re
import shutil
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

APP_NAME = "dn-yt-picker"
DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / APP_NAME
STATE_FILE = DATA_DIR / "state.json"
DEFAULT_ZIPS = Path.home() / "Music" / "DN-YT-Import-zips"
DEFAULT_DN_BASE = "https://music.bloodstream-cafe.xyz"
EXPORT_PATH = "/api/v3/plugins/ext/wanted-export/export"
DEFAULT_EXPORT_URL = DEFAULT_DN_BASE + EXPORT_PATH
DOWNLOADS_DIR = Path.home() / "Downloads"
VERSION = "1.1.0"

_lock = threading.RLock()


# ---------------------------------------------------------------- state

def _fresh_state():
    return {"version": 1, "settings": {"zips_dir": str(DEFAULT_ZIPS), "tag_mbids": True,
                                       "dn_base": DEFAULT_DN_BASE},
            "entries": {}, "order": []}


def load_state():
    try:
        st = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        base = _fresh_state()
        base.update(st)
        base["settings"] = {**_fresh_state()["settings"], **st.get("settings", {})}
        return base
    except Exception:
        return _fresh_state()


def save_state(st):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STATE_FILE)



# ---------------------------------------------------------------- DroppedNeedle login (local, 0600)

def config_dir():
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_NAME


def creds_file():
    return config_dir() / "credentials.json"


def load_credentials():
    """Read the local login file. Never log the result."""
    path = creds_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        return {
            "base_url": str(data.get("base_url") or DEFAULT_DN_BASE).strip().rstrip("/"),
            "username": str(data.get("username") or "").strip(),
            "password": str(data.get("password") or ""),
        }
    except FileNotFoundError:
        return {}
    except Exception:
        return {}


def credentials_ready(creds=None):
    creds = creds if creds is not None else load_credentials()
    return bool(creds.get("username") and creds.get("password") and creds.get("base_url"))


def credentials_public(creds=None):
    """Status for the UI: no password."""
    creds = creds if creds is not None else load_credentials()
    return {
        "configured": credentials_ready(creds),
        "username": creds.get("username") or "",
        "base_url": creds.get("base_url") or DEFAULT_DN_BASE,
        "has_password": bool(creds.get("password")),
    }


def save_credentials(username, password, base_url=None, keep_password=True):
    """Write ~/.config/dn-yt-picker/credentials.json as 0600. Empty username forgets the file."""
    existing = load_credentials()
    username = (username or "").strip()
    if keep_password and not password:
        password = existing.get("password") or ""
    base = (base_url or existing.get("base_url") or DEFAULT_DN_BASE).strip().rstrip("/")
    if base and not base.startswith(("https://", "http://")):
        raise ValueError("The DroppedNeedle address must start with https:// or http://")
    path = creds_file()
    if not username:
        if path.exists():
            path.unlink()
        return
    d = config_dir()
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    tmp = path.with_suffix(".tmp")
    payload = {"base_url": base, "username": username, "password": password or ""}
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    os.chmod(path, 0o600)


class DnAuthError(ValueError):
    pass


def _http_json(method, url, body=None, token=None, timeout=30):
    data = None if body is None else json.dumps(body).encode()
    headers = {"User-Agent": f"dn-yt-picker/{VERSION}", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read() if exc.fp else b""
        try:
            parsed = json.loads(raw) if raw else None
        except Exception:
            parsed = None
        return exc.code, parsed


def dn_login(base_url, username, password):
    """Sign in the same way the wanted-export plugin does. Returns a bearer token."""
    code, data = _http_json(
        "POST",
        base_url.rstrip("/") + "/api/v3/auth/login",
        {"username": username, "password": password, "transport": "bearer"},
        timeout=20,
    )
    if code == 401:
        raise DnAuthError("DroppedNeedle refused the username or password.")
    if code == 403:
        raise DnAuthError("Password sign-in is turned off on this DroppedNeedle, or this account cannot use it.")
    if code != 200 or not isinstance(data, dict) or not data.get("token"):
        raise DnAuthError("DroppedNeedle sign-in failed (HTTP %s)." % code)
    return data["token"]


def fetch_export_json(base_url, token, refresh=False, timeout=30):
    url = base_url.rstrip("/") + EXPORT_PATH
    if refresh:
        url += ("&" if "?" in url else "?") + "refresh=1"
    code, data = _http_json("GET", url, token=token, timeout=timeout)
    if code == 401:
        raise DnAuthError("DroppedNeedle did not accept the session. Check the username and password.")
    if code == 403:
        raise DnAuthError("That account is not an admin. The export is admin-only.")
    if code == 404:
        raise DnAuthError("The wanted-export plugin is not enabled, or the address is wrong.")
    if code == 202:
        raise DnAuthError("The first export is still being built. Press Refresh in a minute.")
    if code != 200:
        raise DnAuthError("Could not read the wanted list (HTTP %s)." % code)
    if isinstance(data, dict) and data.get("error"):
        raise DnAuthError(str(data["error"]))
    return data


def fetch_wanted(refresh=False):
    """Log in with the saved credentials and return parsed wanted entries (and the raw snapshot)."""
    creds = load_credentials()
    if not credentials_ready(creds):
        raise DnAuthError("Enter your DroppedNeedle admin username and password in Settings first.")
    token = dn_login(creds["base_url"], creds["username"], creds["password"])
    try:
        data = fetch_export_json(creds["base_url"], token, refresh=refresh)
    finally:
        token = None  # drop the reference; never logged
    entries = parse_export_data(data)
    return entries, data


def parse_export_data(data):
    if data is None:
        raise ValueError("Empty answer from DroppedNeedle.")
    if isinstance(data, (dict, list)):
        return parse_export(json.dumps(data))
    return parse_export(str(data))


# ---------------------------------------------------------------- import

def _int(v):
    try:
        return int(str(v).strip())
    except Exception:
        return None


def _norm_entry(raw):
    typ = "single" if str(raw.get("type", "album")).lower() in ("single", "track", "song") else "album"
    artist = (raw.get("artist") or "").strip()
    album = (raw.get("album") or "").strip()
    title = (raw.get("title") or "").strip()
    tracks = []
    for t in raw.get("tracks") or []:
        tt = (t.get("title") or "").strip()
        tracks.append({
            "disc": _int(t.get("disc")) or 1, "no": _int(t.get("no")),
            "title": tt, "length_seconds": _int(t.get("length_seconds")),
            "recording_mbid": (t.get("recording_mbid") or "").strip() or None,
        })
    if typ == "single" and not tracks and title:
        tracks = [{"disc": 1, "no": None, "title": title, "length_seconds": _int(raw.get("duration_seconds")),
                   "recording_mbid": (raw.get("mbid") or None)}]
    if typ == "album" and not album:
        album = title
    mbid = (raw.get("mbid") or "").strip()
    key = mbid or slug(f"{artist}-{album}-{title}")
    for i, t in enumerate(tracks):
        t.setdefault("state", {})
    return {
        "id": f"{typ}:{key}", "type": typ, "artist": artist, "album": album, "title": title or album,
        "year": _int(raw.get("year")), "mbid": mbid or None,
        "release_group_mbid": (raw.get("release_group_mbid") or "").strip() or None,
        "artist_mbid": (raw.get("artist_mbid") or "").strip() or None,
        "status": raw.get("status") or "", "requested_by": raw.get("requested_by"),
        "last_error": raw.get("last_error"), "tracks": tracks,
    }


def parse_export(text):
    """Accept the plugin's JSON, a bare JSON list, or the plugin's CSV."""
    text = text.lstrip("\ufeff")
    s = text.lstrip()
    if s[:1] in "[{":
        data = json.loads(text)
        if isinstance(data, dict) and "csv" in data and "entries" not in data:  # /csv route answer
            return parse_export(data["csv"])
        entries = data.get("entries") if isinstance(data, dict) else data
        if not isinstance(entries, list):
            raise ValueError("No 'entries' list in that file.")
        return [_norm_entry(e) for e in entries if isinstance(e, dict)]
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise ValueError("The CSV has no rows.")
    groups = {}
    for r in rows:
        r = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        typ = (r.get("type") or "album").lower()
        gk = (typ, r.get("mbid") or "", r.get("artist", ""), r.get("album", ""), r.get("title", "") if typ != "album" else "")
        g = groups.setdefault(gk, {"type": typ, "artist": r.get("artist"), "album": r.get("album"),
                                   "title": r.get("title") if typ != "album" else r.get("album"),
                                   "year": r.get("year"), "mbid": r.get("mbid"),
                                   "release_group_mbid": r.get("release_group_mbid"),
                                   "artist_mbid": r.get("artist_mbid"), "status": r.get("status"),
                                   "requested_by": r.get("requested_by"), "last_error": r.get("last_error"),
                                   "tracks": []})
        if r.get("title") or typ != "album":
            g["tracks"].append({"disc": r.get("disc"), "no": r.get("track_no") or r.get("no"), "title": r.get("title"),
                                "length_seconds": r.get("length_seconds"), "recording_mbid": r.get("recording_mbid")})
    return [_norm_entry(g) for g in groups.values()]


def merge_import(st, entries):
    added = updated = 0
    for e in entries:
        old = st["entries"].get(e["id"])
        if old is None:
            st["entries"][e["id"]] = e
            st["order"].append(e["id"])
            added += 1
            continue
        # keep picks/candidates where the track still lines up
        if len(old["tracks"]) == len(e["tracks"]):
            for ot, nt in zip(old["tracks"], e["tracks"]):
                nt["state"] = ot.get("state", {})
        elif not e["tracks"]:
            e["tracks"] = old["tracks"]
        st["entries"][e["id"]] = e
        updated += 1
    return added, updated



def export_urls(base=None):
    """(open url, rebuild url) for the plugin's export route."""
    base = (base or DEFAULT_EXPORT_URL).strip() or DEFAULT_EXPORT_URL
    if "refresh=" in base:
        return base, base
    sep = "&" if "?" in base else "?"
    return base, base + sep + "refresh=1"


def _looks_like_export(path: Path):
    name = path.name.lower()
    if name.startswith("wanted") or name.startswith("dn-wanted"):
        return True
    if not name.endswith((".json", ".csv")) and name != "export":
        return False
    try:
        if path.stat().st_size > 20_000_000:
            return False
        head = path.read_text(encoding="utf-8", errors="replace")[:4000]
    except Exception:
        return False
    return "dn-wanted-export" in head or (head.lstrip().startswith("{") and '"entries"' in head) or (
        head.lstrip().startswith("type,artist,album")
    )


def find_latest_export(folder=None):
    """Newest wanted*.json (or a recognised export) in ~/Downloads."""
    folder = Path(folder or DOWNLOADS_DIR)
    if not folder.is_dir():
        return None
    found = []
    for pat in ("wanted*.json", "wanted*.csv", "dn-wanted*.json", "dn-wanted*.csv",
                "export", "export.json", "export*.json"):
        for pth in folder.glob(pat):
            if pth.is_file() and _looks_like_export(pth):
                found.append(pth)
    if not found:
        return None
    return max(found, key=lambda pth: pth.stat().st_mtime)


# ---------------------------------------------------------------- helpers

def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", s.lower())).strip("-")[:80] or "x"


_junk = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")


def toks(s):
    s = unicodedata.normalize("NFKC", s or "").lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return [w for w in s.split() if w]


def safe_name(s, fallback="Unknown"):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (s or "").strip())
    s = re.sub(r"\s+", " ", s).strip(" .")
    return (s[:120].strip(" .") or fallback)


def fmt_dur(sec):
    if not sec and sec != 0:
        return ""
    sec = int(sec)
    return f"{sec // 60}:{sec % 60:02d}"


# ---------------------------------------------------------------- search

BAD_WORDS = ["live", "cover", "remix", "karaoke", "instrumental", "reaction", "nightcore", "sped up", "slowed",
             "8d", "reverb", "tutorial", "piano", "acoustic", "mashup", "medley", "extended", "1 hour", "loop"]


def score_candidate(c, artist, title, expect_len):
    ct = toks(c.get("title"))
    chan = toks(c.get("channel"))
    want = toks(title)
    art = toks(artist)
    s = 0.0
    if want:
        s += 2.0 * sum(1 for w in want if w in ct) / len(want)
    if art:
        s += 1.0 * (sum(1 for w in art if w in ct or w in chan) / len(art))
    d = c.get("duration")
    if expect_len and d:
        diff = abs(d - expect_len)
        s += 1.5 if diff <= 3 else 1.0 if diff <= 8 else 0.4 if diff <= 20 else -0.5
        if d > expect_len * 2.5:
            s -= 1.5
    elif d and d > 900:
        s -= 1.0
    ctext = " ".join(ct)
    wtext = " ".join(want)
    for bw in BAD_WORDS:
        if bw in ctext and bw not in wtext:
            s -= 0.8
    if (c.get("channel") or "").endswith(" - Topic"):
        s += 0.7
    if "official" in " ".join(chan):
        s += 0.3
    return round(s, 2)


def _cand(e, source):
    vid = e.get("id")
    if not vid or len(vid) != 11 or not e.get("title"):  # skips channels and untitled rows
        return None
    dur = e.get("duration")
    return {
        "id": vid, "title": e.get("title") or "", "channel": e.get("channel") or e.get("uploader") or "",
        "duration": int(dur) if dur else None, "views": e.get("view_count"),
        "url": f"https://www.youtube.com/watch?v={vid}", "source": source,
    }


def _ydl(extra=None):
    import yt_dlp
    opts = {"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": True,
            "socket_timeout": 20, "noprogress": True}
    opts.update(extra or {})
    return yt_dlp.YoutubeDL(opts)


def search_youtube(query, n=10):
    out, errors = [], []
    try:
        with _ydl() as y:
            info = y.extract_info(f"ytsearch{n}:{query}", download=False)
        for e in (info or {}).get("entries") or []:
            c = _cand(e, "YouTube")
            if c:
                out.append(c)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"YouTube: {str(exc)[:160]}")
    try:
        with _ydl({"playlistend": n}) as y:
            info = y.extract_info("https://music.youtube.com/search?q=" + urllib.parse.quote(query), download=False)
        for e in (info or {}).get("entries") or []:
            c = _cand(e, "YT Music")
            if c:
                out.append(c)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"YT Music: {str(exc)[:160]}")
    seen, uniq = {}, []
    for c in out:
        if c["id"] in seen:
            prev = seen[c["id"]]
            if c["source"] not in prev["source"]:
                prev["source"] += " + " + c["source"]
            if not prev["duration"] and c["duration"]:
                prev["duration"] = c["duration"]
            continue
        seen[c["id"]] = c
        uniq.append(c)
    return uniq, errors


def search_track(entry, ti, query=None):
    t = entry["tracks"][ti]
    q = (query or "").strip() or f"{entry['artist']} {t['title']}".strip()
    cands, errors = search_youtube(q)
    for c in cands:
        c["score"] = score_candidate(c, entry["artist"], t["title"], t.get("length_seconds"))
    cands.sort(key=lambda c: -c["score"])
    return {"query": q, "cands": cands[:10], "errors": errors}


def resolve_url(url):
    """Describe one pasted YouTube link as a candidate (or a playlist's entries)."""
    with _ydl({"extract_flat": "in_playlist"}) as y:
        info = y.extract_info(url, download=False)
    if info.get("_type") == "playlist":
        return [c for c in (_cand(e, "playlist") for e in info.get("entries") or []) if c], info.get("title")
    c = _cand(info, "pasted")
    if not c:
        raise ValueError("Could not read that link.")
    return [c], None


# ---------------------------------------------------------------- MusicBrainz fallback

def musicbrainz_tracks(rg_mbid):
    ua = {"User-Agent": "dn-yt-picker/1.0 (personal use)"}

    def get(url):
        req = urllib.request.Request(url, headers=ua)
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.load(r)

    rg = get(f"https://musicbrainz.org/ws/2/release-group/{rg_mbid}?inc=releases&fmt=json")
    rels = rg.get("releases") or []
    rels.sort(key=lambda r: (r.get("status") != "Official", r.get("date") or "9999"))
    if not rels:
        raise ValueError("MusicBrainz lists no releases for this album.")
    time.sleep(1.1)
    rel = get(f"https://musicbrainz.org/ws/2/release/{rels[0]['id']}?inc=recordings&fmt=json")
    tracks = []
    for m in rel.get("media") or []:
        for t in m.get("tracks") or []:
            tracks.append({"disc": m.get("position") or 1, "no": t.get("position"), "title": t.get("title") or "",
                           "length_seconds": round(t["length"] / 1000) if t.get("length") else None,
                           "recording_mbid": (t.get("recording") or {}).get("id"), "state": {}})
    if not tracks:
        raise ValueError("MusicBrainz returned no tracks.")
    return tracks


# ---------------------------------------------------------------- download + tag

def tag_file(path, m):
    import mutagen
    from mutagen.mp4 import MP4, MP4FreeForm
    ext = path.suffix.lower()
    year = str(m["year"]) if m.get("year") else None
    mbids = m.get("tag_mbids", True)
    if ext in (".opus", ".ogg", ".oga", ".flac"):
        a = mutagen.File(path)
        if a is None:
            raise ValueError("unreadable audio")
        a["title"] = m["title"]; a["artist"] = m["artist"]; a["albumartist"] = m["artist"]; a["album"] = m["album"]
        if m.get("no"):
            a["tracknumber"] = str(m["no"])
            if m.get("total"):
                a["tracktotal"] = str(m["total"])
        a["discnumber"] = str(m.get("disc") or 1)
        if year:
            a["date"] = year
        a["comment"] = "Source: " + m["source"]
        if mbids:
            if m.get("rg"): a["musicbrainz_releasegroupid"] = m["rg"]
            if m.get("rec"): a["musicbrainz_trackid"] = m["rec"]
            if m.get("artist_mbid"):
                a["musicbrainz_artistid"] = m["artist_mbid"]; a["musicbrainz_albumartistid"] = m["artist_mbid"]
        a.save()
    elif ext in (".m4a", ".mp4"):
        a = MP4(path)
        a["\xa9nam"] = [m["title"]]; a["\xa9ART"] = [m["artist"]]; a["aART"] = [m["artist"]]; a["\xa9alb"] = [m["album"]]
        a["trkn"] = [(m.get("no") or 0, m.get("total") or 0)]
        a["disk"] = [(m.get("disc") or 1, 0)]
        if year:
            a["\xa9day"] = [year]
        a["\xa9cmt"] = ["Source: " + m["source"]]
        if mbids:
            def ff(k, v):
                a["----:com.apple.iTunes:" + k] = [MP4FreeForm(v.encode("utf-8"))]
            if m.get("rg"): ff("MusicBrainz Release Group Id", m["rg"])
            if m.get("rec"): ff("MusicBrainz Track Id", m["rec"])
            if m.get("artist_mbid"):
                ff("MusicBrainz Artist Id", m["artist_mbid"]); ff("MusicBrainz Album Artist Id", m["artist_mbid"])
        a.save()
    elif ext == ".mp3":
        from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1, TPE2, TALB, TRCK, TPOS, TDRC, COMM, TXXX, UFID
        try:
            a = ID3(path)
        except ID3NoHeaderError:
            a = ID3()
        a.add(TIT2(encoding=3, text=m["title"])); a.add(TPE1(encoding=3, text=m["artist"]))
        a.add(TPE2(encoding=3, text=m["artist"])); a.add(TALB(encoding=3, text=m["album"]))
        if m.get("no"):
            a.add(TRCK(encoding=3, text=f"{m['no']}/{m['total']}" if m.get("total") else str(m["no"])))
        a.add(TPOS(encoding=3, text=str(m.get("disc") or 1)))
        if year:
            a.add(TDRC(encoding=3, text=year))
        a.add(COMM(encoding=3, lang="eng", desc="", text="Source: " + m["source"]))
        if mbids:
            if m.get("rg"): a.add(TXXX(encoding=3, desc="MusicBrainz Release Group Id", text=m["rg"]))
            if m.get("rec"): a.add(UFID(owner="http://musicbrainz.org", data=m["rec"].encode()))
            if m.get("artist_mbid"):
                a.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=m["artist_mbid"]))
        a.save(path)
    else:
        raise ValueError(f"cannot tag {ext} files")


def track_path(out_dir, entry, ti, ext):
    t = entry["tracks"][ti]
    multi = len({x["disc"] for x in entry["tracks"]}) > 1
    no = t.get("no") or (ti + 1)
    width = 3 if len(entry["tracks"]) > 99 else 2
    album = entry["album"] or entry["title"]
    d = Path(out_dir) / safe_name(entry["artist"]) / safe_name(album)
    if multi:
        d = d / f"Disc {t['disc']}"
    title = t["title"] or f"Track {no}"
    return d / f"{int(no):0{width}d} - {safe_name(title, 'Track')}{ext}"


def download_track(entry, ti, out_dir, tag_mbids, progress=lambda s: None):
    """Download the picked candidate's best audio, keep its native codec, tag it, file it."""
    import yt_dlp
    t = entry["tracks"][ti]
    pick = t["state"].get("pick")
    if not pick:
        raise ValueError("nothing picked")
    tmp = Path(tempfile.mkdtemp(prefix="dn-yt-"))
    try:
        def hook(d):
            if d.get("status") == "downloading":
                progress("downloading " + (d.get("_percent_str") or "").strip())
            elif d.get("status") == "finished":
                progress("extracting audio")
        opts = {"format": "bestaudio/best", "outtmpl": str(tmp / "%(id)s.%(ext)s"), "noplaylist": True,
                "quiet": True, "no_warnings": True, "noprogress": True, "progress_hooks": [hook],
                "socket_timeout": 30, "retries": 5,
                "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "best"}]}
        with yt_dlp.YoutubeDL(opts) as y:
            y.download([pick["url"]])
        files = [p for p in tmp.iterdir() if p.is_file()]
        if not files:
            raise RuntimeError("yt-dlp produced no file")
        src = max(files, key=lambda p: p.stat().st_size)
        dest = track_path(out_dir, entry, ti, src.suffix.lower())
        dest.parent.mkdir(parents=True, exist_ok=True)
        meta = {"title": t["title"] or f"Track {ti+1}", "artist": entry["artist"], "album": entry["album"] or entry["title"],
                "no": t.get("no") or (ti + 1), "total": len(entry["tracks"]), "disc": t.get("disc") or 1,
                "year": entry.get("year"), "rg": entry.get("release_group_mbid") or (entry["mbid"] if entry["type"] == "album" else None),
                "rec": t.get("recording_mbid"), "artist_mbid": entry.get("artist_mbid"),
                "source": pick["url"], "tag_mbids": tag_mbids}
        warn = None
        try:
            tag_file(src, meta)
        except Exception as exc:  # noqa: BLE001
            warn = f"not tagged: {exc}"
        if dest.exists():
            dest = dest.with_name(dest.stem + f" ({int(time.time())})" + dest.suffix)
        shutil.move(str(src), str(dest))
        return str(dest), warn
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def make_zip(entry, zips_dir):
    """One zip per album whose top folder is 'Artist - Album', for DN's drop import."""
    files = []
    for i, t in enumerate(entry["tracks"]):
        f = t["state"].get("file")
        if f and os.path.exists(f):
            files.append((i, Path(f)))
    if not files:
        return None
    top = safe_name(f"{entry['artist']} - {entry['album'] or entry['title']}")
    Path(zips_dir).mkdir(parents=True, exist_ok=True)
    zp = Path(zips_dir) / f"{top}.zip"
    with zipfile.ZipFile(zp, "w", zipfile.ZIP_STORED) as z:
        for i, f in files:
            multi = len({x["disc"] for x in entry["tracks"]}) > 1
            rel = (f"Disc {entry['tracks'][i]['disc']}/" if multi else "") + f.name
            z.write(f, f"{top}/{rel}")
    return str(zp)


def download_entry_to_zip(entry, zips_dir, tag_mbids, progress=lambda s: None):
    """Download every picked track into a temp tree, tag them, zip as Artist - Album.zip, then delete the tree.

    Nothing is left in a standing output folder. Already-picked tracks are fetched again
    if their earlier files were cleaned up (the usual case after a previous zip).
    """
    tmp_root = Path(tempfile.mkdtemp(prefix="dn-yt-work-"))
    try:
        any_ok = False
        for ti, t in enumerate(entry["tracks"]):
            s = t.setdefault("state", {})
            if not s.get("pick"):
                continue
            s["status"] = "downloading"
            s["progress"] = "starting"
            s.pop("error", None)
            s.pop("warning", None)
            try:
                path, warn = download_track(entry, ti, tmp_root, tag_mbids, progress)
                s["status"] = "done"
                s["file"] = path
                s.pop("progress", None)
                if warn:
                    s["warning"] = warn
                any_ok = True
            except Exception as exc:  # noqa: BLE001
                s["status"] = "error"
                s["error"] = str(exc)[:300]
                s.pop("progress", None)
        if not any_ok:
            raise RuntimeError("No tracks were downloaded.")
        zp = make_zip(entry, zips_dir)
        if not zp:
            raise RuntimeError("The zip could not be created.")
        return zp
    finally:
        for t in entry["tracks"]:
            f = (t.get("state") or {}).get("file")
            if f and str(f).startswith(str(tmp_root)):
                t["state"]["file"] = None
                t["state"]["in_zip"] = True
        shutil.rmtree(tmp_root, ignore_errors=True)
