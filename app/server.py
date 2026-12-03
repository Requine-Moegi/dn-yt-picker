#!/usr/bin/env python3
"""dn-yt-picker: a small local web app (127.0.0.1 only) to find YouTube sources for
songs DroppedNeedle could not get, and to file the picked audio ready for DN's import."""
from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
RUN_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / core.APP_NAME
RUN_FILE = RUN_DIR / "run.json"
PORT = int(os.environ.get("DN_YT_PORT", "47865"))
TOKEN = secrets.token_urlsafe(16)

ST = core.load_state()
search_pool = ThreadPoolExecutor(max_workers=3)
dl_pool = ThreadPoolExecutor(max_workers=1)
busy = {"search": 0, "download": 0}
last_seen = {"t": time.time(), "ever": False}
mpv = {"proc": None}


def persist():
    with core._lock:
        core.save_state(ST)


def get_track(eid, ti):
    e = ST["entries"][eid]
    return e, e["tracks"][ti]


# ------------------------------------------------------------ jobs

def job_search(eid, ti, query=None):
    e, t = get_track(eid, ti)
    t["state"]["status"] = "searching"
    try:
        res = core.search_track(e, ti, query)
        s = t["state"]
        s["cands"], s["query"], s["errors"] = res["cands"], res["query"], res["errors"]
        s["status"] = "found" if res["cands"] else "none"
        if not res["cands"]:
            s["error"] = "; ".join(res["errors"]) or "no results"
        else:
            s.pop("error", None)
    except Exception as exc:  # noqa: BLE001
        t["state"]["status"] = "error"
        t["state"]["error"] = str(exc)[:300]
    finally:
        busy["search"] -= 1
        persist()


def job_download(eid):
    e = ST["entries"][eid]
    out = ST["settings"]["out_dir"]
    ok = failed = 0
    for ti, t in enumerate(e["tracks"]):
        s = t["state"]
        if not s.get("pick") or s.get("status") == "done":
            continue
        s["status"] = "downloading"; s["progress"] = "starting"; s.pop("error", None); s.pop("warning", None)
        try:
            def prog(p, s=s):
                s["progress"] = p
            path, warn = core.download_track(e, ti, out, ST["settings"].get("tag_mbids", True), prog)
            s["status"] = "done"; s["file"] = path; s.pop("progress", None)
            if warn:
                s["warning"] = warn
            ok += 1
        except Exception as exc:  # noqa: BLE001
            s["status"] = "error"; s["error"] = str(exc)[:300]; s.pop("progress", None)
            failed += 1
        persist()
    try:
        z = core.make_zip(e, ST["settings"]["zips_dir"])
        e["zip"] = z
    except Exception as exc:  # noqa: BLE001
        e["zip_error"] = str(exc)[:200]
    busy["download"] -= 1
    persist()


# ------------------------------------------------------------ API

def view():
    url, refresh = core.export_urls(ST["settings"].get("export_url"))
    st = {"settings": ST["settings"], "order": ST["order"], "entries": ST["entries"],
          "busy": busy["search"] > 0 or busy["download"] > 0,
          "mpv": bool(shutil.which("mpv")), "ytdlp": ytdlp_version(),
          "export_url": url, "export_refresh_url": refresh, "version": core.VERSION}
    return st


_yv = {}


def ytdlp_version():
    if "v" not in _yv:
        try:
            import yt_dlp.version
            _yv["v"] = yt_dlp.version.__version__
        except Exception:
            _yv["v"] = "missing"
    return _yv["v"]


def api(path, body):
    with core._lock:
        pass
    if path == "/api/state":
        return view()
    if path == "/api/import":
        entries = core.parse_export(body["text"])
        added, updated = core.merge_import(ST, entries)
        persist()
        return {"added": added, "updated": updated, "total": len(entries)}
    if path == "/api/settings":
        for k in ("out_dir", "zips_dir"):
            if body.get(k):
                ST["settings"][k] = str(Path(body[k]).expanduser())
        if "tag_mbids" in body:
            ST["settings"]["tag_mbids"] = bool(body["tag_mbids"])
        if "export_url" in body:
            url = str(body.get("export_url") or "").strip()
            if url and not url.startswith(("https://", "http://")):
                raise ValueError("The export URL must start with https:// or http://")
            ST["settings"]["export_url"] = url or core.DEFAULT_EXPORT_URL
        persist()
        return {"ok": True}
    if path == "/api/import-latest":
        found = core.find_latest_export()
        if not found:
            raise ValueError("No wanted.json (or similar) found in %s" % core.DOWNLOADS_DIR)
        text = found.read_text(encoding="utf-8")
        entries = core.parse_export(text)
        added, updated = core.merge_import(ST, entries)
        persist()
        return {"added": added, "updated": updated, "total": len(entries), "path": str(found), "name": found.name}
    if path == "/api/search":
        eid = body["entry"]
        e = ST["entries"][eid]
        idxs = [body["track"]] if body.get("track") is not None else list(range(len(e["tracks"])))
        n = 0
        for ti in idxs:
            s = e["tracks"][ti]["state"]
            if s.get("status") in ("searching", "downloading", "done") and body.get("track") is None:
                continue
            if body.get("track") is None and s.get("cands"):
                continue  # "search all" only fills tracks never searched
            s["status"] = "searching"
            busy["search"] += 1
            search_pool.submit(job_search, eid, ti, body.get("query"))
            n += 1
        return {"queued": n}
    if path == "/api/pick":
        e, t = get_track(body["entry"], body["track"])
        cid = body.get("id")
        s = t["state"]
        if s.get("status") == "done":
            s["status"] = "found"; s.pop("file", None)  # re-pick means a new download
        s["pick"] = next((c for c in s.get("cands", []) if c["id"] == cid), None) if cid else None
        if cid and not s["pick"]:
            raise ValueError("unknown candidate")
        persist()
        return {"ok": True}
    if path == "/api/paste":
        e, t = get_track(body["entry"], body["track"])
        cands, title = core.resolve_url(body["url"].strip())
        s = t["state"]
        if len(cands) == 1:
            c = cands[0]
            c["score"] = core.score_candidate(c, e["artist"], t["title"], t.get("length_seconds"))
            c["source"] = "pasted"
            s["cands"] = [x for x in s.get("cands", []) if x["id"] != c["id"]]
            s["cands"].insert(0, c)
            s["pick"] = c
            if s.get("status") == "done":
                s.pop("file", None)
            s["status"] = "found"; s.pop("error", None)
            persist()
            return {"ok": True}
        raise ValueError("That link is a playlist. Use 'Load playlist' on the album instead.")
    if path == "/api/playlist":
        e = ST["entries"][body["entry"]]
        cands, title = core.resolve_url(body["url"].strip())
        if len(cands) < 2:
            raise ValueError("That link does not look like a playlist.")
        for c in cands:
            c["source"] = "playlist"
        for ti, t in enumerate(e["tracks"]):
            s = t["state"]
            if s.get("status") in ("done", "downloading"):
                continue
            pool = [dict(c) for c in cands]
            for c in pool:
                c["score"] = core.score_candidate(c, e["artist"], t["title"], t.get("length_seconds"))
                # playlists usually follow track order: a small bonus for the same position
                if ti < len(cands) and c["id"] == cands[ti]["id"]:
                    c["score"] = round(c["score"] + 0.8, 2)
            pool.sort(key=lambda c: -c["score"])
            keep = pool[:6]
            s["cands"] = keep + [x for x in s.get("cands", []) if x["id"] not in {k["id"] for k in keep}][:4]
            s["status"] = "found"
        persist()
        return {"ok": True, "title": title, "entries": len(cands)}
    if path == "/api/musicbrainz-tracks":
        e = ST["entries"][body["entry"]]
        rg = e.get("release_group_mbid") or e.get("mbid")
        if not rg:
            raise ValueError("This entry has no MusicBrainz id.")
        e["tracks"] = core.musicbrainz_tracks(rg)
        persist()
        return {"tracks": len(e["tracks"])}
    if path == "/api/download":
        eid = body["entry"]
        e = ST["entries"][eid]
        if not any(t["state"].get("pick") and t["state"].get("status") != "done" for t in e["tracks"]):
            raise ValueError("Nothing picked that still needs downloading.")
        for t in e["tracks"]:
            if t["state"].get("pick") and t["state"].get("status") != "done":
                t["state"]["status"] = "queued"
        busy["download"] += 1
        dl_pool.submit(job_download, eid)
        return {"ok": True}
    if path == "/api/preview":
        stop_mpv()
        if not shutil.which("mpv"):
            raise ValueError("mpv is not installed; use the embedded player or Open on YouTube.")
        ytdlp = Path(sys.executable).parent / "yt-dlp"
        cmd = ["mpv", "--no-video", "--no-terminal", "--force-window=no", "--ytdl-format=bestaudio/best"]
        if ytdlp.exists():
            cmd.append(f"--script-opts=ytdl_hook-ytdl_path={ytdlp}")
        cmd.append(body["url"])
        mpv["proc"] = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}
    if path == "/api/preview-stop":
        stop_mpv()
        return {"ok": True}
    if path == "/api/open-folder":
        target = body.get("which", "out_dir")
        p = Path(ST["settings"][target])
        p.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}
    if path == "/api/remove":
        for eid in body["entries"]:
            if eid in ST["entries"]:
                del ST["entries"][eid]
                ST["order"].remove(eid)
        persist()
        return {"ok": True}
    if path == "/api/quit":
        threading.Thread(target=lambda: (time.sleep(0.3), os._exit(0)), daemon=True).start()
        return {"ok": True}
    raise KeyError(path)


def stop_mpv():
    p = mpv.get("proc")
    if p and p.poll() is None:
        p.terminate()
    mpv["proc"] = None


# ------------------------------------------------------------ HTTP

class Handler(BaseHTTPRequestHandler):
    server_version = "dn-yt-picker"

    def log_message(self, *a):
        pass

    def _host_ok(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        path = urlparse(self.path).path
        files = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                 "/style.css": ("style.css", "text/css; charset=utf-8"), "/icon.svg": ("icon.svg", "image/svg+xml")}
        if path in files:
            name, ct = files[path]
            data = (STATIC / name).read_bytes()
            if path == "/" and urlparse(self.path).query == "t=" + TOKEN:
                boot = json.dumps(view(), ensure_ascii=False).replace("</", "<\\/")
                data = data.replace(b'type="application/json">null</script>',
                                    b'type="application/json">' + boot.encode() + b'</script>', 1)
            return self._send(200, data, ct)
        if path == "/api/state":
            return self._post_like(path, {})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, {"error": "bad host"})
        n = int(self.headers.get("Content-Length") or 0)
        if n > 20_000_000:
            return self._send(413, {"error": "too large"})
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._send(400, {"error": "bad json"})
        self._post_like(urlparse(self.path).path, body)

    def _post_like(self, path, body):
        if self.headers.get("X-Token") != TOKEN:
            return self._send(403, {"error": "bad token; open the app from its launcher"})
        if path == "/api/state":
            last_seen["t"] = time.time(); last_seen["ever"] = True
        try:
            self._send(200, api(path, body))
        except KeyError as exc:
            self._send(404, {"error": f"unknown {exc}"})
        except Exception as exc:  # noqa: BLE001
            self._send(400, {"error": str(exc)[:400]})


def watchdog():
    """Exit when the browser tab has been gone for 10 minutes and nothing is running."""
    while True:
        time.sleep(30)
        if last_seen["ever"] and time.time() - last_seen["t"] > 600 and not (busy["search"] or busy["download"]):
            os._exit(0)


def main():
    # anything left "searching/downloading" by a crash is reset
    for e in ST["entries"].values():
        for t in e["tracks"]:
            if t["state"].get("status") in ("searching", "downloading", "queued"):
                t["state"]["status"] = "found" if t["state"].get("cands") else ""
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    RUN_FILE.write_text(json.dumps({"port": PORT, "token": TOKEN, "pid": os.getpid()}))
    os.chmod(RUN_FILE, 0o600)
    url = f"http://127.0.0.1:{PORT}/?t={TOKEN}"
    print("dn-yt-picker running at", url, flush=True)
    threading.Thread(target=watchdog, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    finally:
        try:
            RUN_FILE.unlink()
        except Exception:
            pass


if __name__ == "__main__":
    main()
