"""Run real HTTP replicas on loopback using only the standard library."""
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
CH40 = HERE.parent / "ch40"
sys.path.insert(0, str(CH40))
from gate import admit
from prepare import prepare
from snapshot import audit, digest, install

LOG = HERE.parent / "ch29/runs/20261119T091508_955774Z/log.db"


def wrong_release(good, bad):
    shutil.copytree(good, bad)
    with closing(sqlite3.connect(bad / "alert.db")) as db:
        with db:
            cursor = db.execute("UPDATE history SET seen=86418 WHERE pos=3 AND seen=86420")
            if cursor.rowcount != 1:
                raise ValueError("unexpected starting ledger")
    path = bad / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf8"))
    manifest["files"]["alert.db"] = digest(bad / "alert.db")
    path.write_text(json.dumps(manifest, sort_keys=True), encoding="utf8")


@contextmanager
def serve(state):
    cmd = [sys.executable, str(CH40 / "snapshot.py"), "serve",
           str(state), "127.0.0.1", "0"]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True) as proc:
        try:
            line = proc.stdout.readline().split()
            if len(line) != 2 or line[0] != "listening":
                raise RuntimeError(f"server startup failed: {line}")
            yield "http://127.0.0.1:" + str(int(line[1]))
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def probe(base, path):
    with urlopen(base + path, timeout=3) as response:
        return response.status, json.load(response)


def main(root):
    good, bad = root / "seed", root / "wrong"
    prepare(LOG, good)
    wrong_release(good, bad)
    with ExitStack() as stack:
        apis = []
        for label, seed in (("old", good), ("candidate", bad)):
            state = root / label
            install(seed, state)
            api = stack.enter_context(serve(state))
            apis.append(api)
            print(label, "ready", probe(api, "/ready")[0])
        counts = [len(probe(apis[i % 2], "/history?at=86419")[1]["rows"])
                  for i in range(6)]
        print("ungated", counts)
        assert counts == [3, 4, 3, 4, 3, 4]
        try:
            admit(bad, root / "blocked")
        except ValueError as exc:
            if "history differs at 86419" not in str(exc):
                raise
            print("blocked at 86419")
        else:
            raise AssertionError("bad release admitted")
        audit(apis[0])
        admit(good, root / "replacement")
        with serve(root / "replacement") as replacement:
            audit(replacement)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        main(Path(tmp).resolve())
