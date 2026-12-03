#!/usr/bin/env python3
"""End-to-end check using a throwaway data/output folder. Run with the app's venv python:
   venv/bin/python tests/e2e.py [song-index]    (needs internet; downloads one song)"""
import json, os, subprocess, sys, tempfile, time, urllib.request, shutil
from pathlib import Path

APP = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="dn-yt-e2e-"))
env = dict(os.environ, XDG_DATA_HOME=str(tmp / "data"), XDG_STATE_HOME=str(tmp / "state"), DN_YT_PORT="47999")
proc = subprocess.Popen([sys.executable, str(APP / "app/server.py"), "--no-browser"], env=env, stdout=subprocess.PIPE, text=True)
line = proc.stdout.readline()
tok = line.split("?t=")[1].strip()
def call(path, body=None):
    req = urllib.request.Request("http://127.0.0.1:47999" + path, method="POST" if body is not None else "GET",
        headers={"X-Token": tok, "Content-Type": "application/json"}, data=json.dumps(body).encode() if body is not None else None)
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{path}: {e.code} {e.read()[:300]}")
try:
    assert call("/api/state")["order"] == []
    print("import:", call("/api/import", {"text": (APP / "tests/sample_export.json").read_text()}))
    call("/api/settings", {"out_dir": str(tmp / "out"), "zips_dir": str(tmp / "zips")})
    st = call("/api/state"); eid = st["order"][0]; print("entry:", eid)
    call("/api/search", {"entry": eid, "track": 0})
    for _ in range(60):
        s = call("/api/state")["entries"][eid]["tracks"][0]["state"]
        if s.get("status") not in ("searching",): break
        time.sleep(1)
    print("search status:", s.get("status"), s.get("error"), s.get("errors"))
    for c in s.get("cands", []): print(f"  {c['score']:5} {c['source']:<18} {c['title'][:60]!r} | {c['channel'][:25]} | {c['duration']}s | {c['url']}")
    assert s["cands"], "no candidates"
    call("/api/pick", {"entry": eid, "track": 0, "id": s["cands"][0]["id"]})
    call("/api/download", {"entry": eid})
    for _ in range(180):
        e = call("/api/state")["entries"][eid]; s = e["tracks"][0]["state"]
        if s.get("status") in ("done", "error"): break
        time.sleep(1)
    print("download:", s.get("status"), s.get("error"), s.get("warning"), s.get("file"))
    assert s.get("status") == "done"
    f = Path(s["file"]); print("size", f.stat().st_size, "ext", f.suffix)
    import mutagen
    a = mutagen.File(f, easy=False); print("tags:", {k: str(v)[:60] for k, v in (a.tags or {}).items()})
    print("probe:", subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,bit_rate", "-of", "csv=p=0", str(f)], capture_output=True, text=True).stdout.strip())
    print("zip:", e.get("zip"))
    import zipfile; print(zipfile.ZipFile(e["zip"]).namelist())
    print("tree:"); [print("  ", p.relative_to(tmp / "out")) for p in sorted((tmp / "out").rglob("*")) if p.is_file()]
    print("leftover tmp dirs:", [p for p in Path(tempfile.gettempdir()).glob("dn-yt-*") if p != tmp and p.is_dir()])
finally:
    proc.terminate(); proc.wait(5); shutil.rmtree(tmp, ignore_errors=True)
    print("cleaned", tmp)
