"""Login and export-fetch checks against a local mock. No real password is used."""
from __future__ import annotations

import json, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE / "app"))

tmp = Path(tempfile.mkdtemp(prefix="dn-yt-fetch-"))
os.environ["XDG_CONFIG_HOME"] = str(tmp / "config")
os.environ["XDG_DATA_HOME"] = str(tmp / "data")

import core  # noqa: E402

TOKEN = "tok-test-not-a-real-secret"
SAMPLE = {
    "format": "dn-wanted-export", "version": 1, "generated_at": "2026-12-03T17:00:00Z", "count": 1,
    "entries": [{"type": "album", "artist": "Two Feathers", "album": "Metal: Hellsinger", "title": "Metal: Hellsinger",
                 "status": "stopped", "mbid": "rg-1", "release_group_mbid": "rg-1",
                 "tracks": [{"disc": 1, "no": 1, "title": "Stygia", "length_seconds": 210}]}],
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def sendj(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        if self.path.endswith("/api/v3/auth/login"):
            if body.get("username") == "admin" and body.get("password") == "pw" and body.get("transport") == "bearer":
                return self.sendj(200, {"token": TOKEN, "user": {"name": "admin"}})
            return self.sendj(401, {"error": "no"})
        self.sendj(404, {})

    def do_GET(self):
        if "/plugins/ext/wanted-export/export" not in self.path:
            return self.sendj(404, {})
        auth = self.headers.get("Authorization")
        if auth != "Bearer " + TOKEN:
            return self.sendj(401, {"error": "unauthorised"})
        return self.sendj(200, SAMPLE)


def main():
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%s" % httpd.server_address[1]

    # unauthenticated export is 401
    code, _ = core._http_json("GET", base + core.EXPORT_PATH)
    assert code == 401, code

    # bad login
    try:
        core.dn_login(base, "admin", "wrong")
        raise SystemExit("bad login should fail")
    except core.DnAuthError as e:
        assert "refused" in str(e)

    # good login + fetch
    token = core.dn_login(base, "admin", "pw")
    assert token == TOKEN
    data = core.fetch_export_json(base, token)
    entries = core.parse_export_data(data)
    assert len(entries) == 1 and entries[0]["album"] == "Metal: Hellsinger"

    # credentials file is 0600 and is not echoed by credentials_public
    core.save_credentials("admin", "pw", base)
    path = core.creds_file()
    assert path.exists()
    mode = path.stat().st_mode & 0o777
    assert mode == 0o600, oct(mode)
    pub = core.credentials_public()
    assert pub["configured"] and pub["username"] == "admin" and pub["has_password"]
    assert "password" not in pub and "pw" not in json.dumps(pub)

    entries, raw = core.fetch_wanted()
    assert raw["count"] == 1 and entries[0]["tracks"][0]["title"] == "Stygia"

    # saving with a blank password keeps the stored one
    core.save_credentials("admin", "", base, keep_password=True)
    assert core.load_credentials()["password"] == "pw"

    # clearing the username forgets the file
    core.save_credentials("", "", base, keep_password=False)
    assert not path.exists()

    httpd.shutdown()
    print("test_dn_fetch ok")


if __name__ == "__main__":
    main()
