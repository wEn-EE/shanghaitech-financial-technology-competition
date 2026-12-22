"""Run only on the new, offline copy before serving any requests."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from src.social_time import available


def rebuild(market, research):
    if not market.is_file() or not research.is_file():
        raise FileNotFoundError("Expected two prepared databases")
    changes = []
    with closing(sqlite3.connect(market)) as db:
        bounds = db.execute("SELECT min(id),max(id) FROM document WHERE kind='social'").fetchone()
        for i, published, old, meta in db.execute(
            "SELECT id,published_at,available_at,metadata_json FROM document "
            "WHERE id BETWEEN ? AND ? AND kind='social' ORDER BY id", bounds
        ):
            stamp = available(published, json.loads(meta))
            if stamp != old:
                changes.append((stamp, i))
        with db:
            db.executemany("UPDATE document SET available_at=? WHERE id=?", changes)
    print("Updated archived social timestamps:", len(changes), flush=True)
    # Recompute even on retry after an interruption between databases.
    from src.research.context import build
    build(market, research)


if __name__ == "__main__":
    rebuild(Path("data/market.sqlite"), Path("results/research.sqlite"))
