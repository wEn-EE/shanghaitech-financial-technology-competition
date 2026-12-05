"""Produce a sealed teaching snapshot from the chapter 39 after-commit run."""
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from snapshot import NAMES, digest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch39"))
from workflow_lab import experiment


def prepare(log, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        root = Path(tmp)
        run, bundle = root / "run", root / "bundle"
        run.mkdir()
        bundle.mkdir()
        experiment(log, run, "after")
        hashes = {}
        for name in NAMES:
            with closing(sqlite3.connect((run / name).as_uri() + "?mode=ro", uri=True)) as src:
                with closing(sqlite3.connect(bundle / name)) as dst:
                    src.backup(dst)
            hashes[name] = digest(bundle / name)
        manifest = {"format": 1, "case": "ch39-after", "files": hashes}
        (bundle / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf8")
        bundle.rename(destination)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
