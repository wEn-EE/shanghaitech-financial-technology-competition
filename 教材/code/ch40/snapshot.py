"""Install once, serve read-only, and audit the chapter 39 snapshot."""
import hashlib
import json
import shutil
import sqlite3
import sys
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit
from urllib.request import urlopen

NAMES = ("source.db", "feature.db", "state.db", "alert.db")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(folder):
    m = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    if m["format"] != 1 or m["case"] != "ch39-after" or set(m["files"]) != set(NAMES):
        raise ValueError("unexpected snapshot contract")
    for name in NAMES:
        if digest(folder / name) != m["files"][name]:
            raise ValueError("digest mismatch: " + name)
    return m


def install(seed, state):
    expected = verify(seed)
    state.mkdir(parents=True, exist_ok=True)
    target = state / "current"
    if target.exists():
        if verify(target) != expected:
            raise ValueError("existing volume belongs to another snapshot")
        return "reused"
    with TemporaryDirectory(dir=state) as tmp:
        draft = Path(tmp) / "bundle"
        draft.mkdir()
        for name in (*NAMES, "manifest.json"):
            shutil.copyfile(seed / name, draft / name)
        if verify(draft) != expected:
            raise ValueError("source changed during install")
        draft.rename(target)
    return "installed"


def report(folder, at):
    uri = (folder / "alert.db").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute("SELECT pos,seen,opened FROM history WHERE seen<=? ORDER BY pos",
                          (at,)).fetchall()
    return {"at": at, "rows": rows}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        req = urlsplit(self.path)
        if req.path == "/live":
            return self.reply(200, {"live": True})
        if req.path not in ("/ready", "/history"):
            return self.reply(404, {"error": "path"})
        try:
            if req.path == "/ready":
                report(self.server.folder, 0)
                return self.reply(200, {"ready": True})
            q = parse_qs(req.query, keep_blank_values=True)
            if set(q) != {"at"} or len(q["at"]) != 1:
                raise ValueError()
            at = int(q["at"][0])
            if not 0 <= at < 2**63:
                raise ValueError()
            result = report(self.server.folder, at)
        except ValueError:
            return self.reply(400, {"error": "at"})
        except sqlite3.Error:
            return self.reply(503, {"error": "store unavailable"})
        self.reply(200, result)

    def reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def audit(base):
    expected = [[0,190,0], [1,193,0], [2,248,1], [3,86420,1], [4,86425,0]]
    for t in (189, 190, 86419, 86420, 86422, 86424, 86425):
        with urlopen(f"{base}/history?at={t}", timeout=3) as r:
            actual = json.load(r)
        if actual != {"at": t, "rows": [row for row in expected if row[1] <= t]}:
            raise ValueError(f"wrong historical answer at {t}")
    print("7 historical probes passed")


if __name__ == "__main__":
    action, *args = sys.argv[1:]
    if action == "install":
        print(install(*map(Path, args)))
    elif action == "serve":
        folder = Path(args[0]) / "current"
        verify(folder)
        with ThreadingHTTPServer((args[1], int(args[2])), Handler) as server:
            server.folder = folder
            print("listening", server.server_port, flush=True)
            server.serve_forever()
    elif action == "audit":
        audit(args[0])
    else:
        raise SystemExit("use install, serve or audit")
