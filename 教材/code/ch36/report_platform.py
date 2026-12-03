"""Replay one synthetic EQ/GOLD report stream and query its publication history."""
import argparse
import json
import sqlite3
import sys
from contextlib import closing
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch34"))
from schedule_lab import simulate, source_rows


SCHEMA = """
CREATE TABLE IF NOT EXISTS publication (
    pos INTEGER PRIMARY KEY,
    win INTEGER NOT NULL CHECK(win IN (1,2)),
    ver INTEGER NOT NULL CHECK(ver >= 1),
    generated INTEGER NOT NULL,
    pairs INTEGER NOT NULL CHECK(pairs BETWEEN 0 AND 3),
    cov TEXT,
    visible INTEGER NOT NULL CHECK(visible >= generated),
    UNIQUE(win, ver),
    CHECK((pairs < 2 AND cov IS NULL) OR (pairs >= 2 AND cov IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS history_time ON publication(win, visible, ver);
"""


def schedule(log):
    rows = source_rows(log)
    delays, _, _, _ = simulate(rows, quantum=3, batch_limit=2)
    return [(*row, row[3] + delay) for row, delay in zip(rows, delays, strict=True)]


def publish(db, row):
    pos, win, ver, generated, pairs, cov, visible = row
    if cov is not None:
        Fraction(cov)  # Reject nonnumeric payloads before persistence.
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM publication WHERE pos=?", (pos,)).fetchone()
        if old is not None:
            if old != row:
                raise ValueError(f"source conflict at {pos}")
            return "duplicate"
        last, clock = db.execute(
            "SELECT pos, visible FROM publication ORDER BY pos DESC LIMIT 1"
        ).fetchone() or (-1, -1)
        prior, = db.execute(
            "SELECT COALESCE(MAX(ver),0) FROM publication WHERE win=?", (win,)
        ).fetchone()
        if pos != last + 1 or ver != prior + 1 or visible < clock:
            raise ValueError(f"gap or clock regression at {pos}")
        db.execute("INSERT INTO publication VALUES (?,?,?,?,?,?,?)", row)
    return "inserted"


def as_of(db, win, cutoff):
    row = db.execute(
        """SELECT pos,ver,generated,pairs,cov,visible FROM publication
           WHERE win=? AND visible<=? ORDER BY visible DESC,ver DESC LIMIT 1""",
        (win, cutoff),
    ).fetchone()
    result = {"window": win, "as_of": cutoff, "status": "not_published"}
    if row is not None:
        pos, ver, generated, pairs, cov, visible = row
        result.update(status="insufficient" if cov is None else "available",
                      pos=pos, version=ver, generated=generated, pairs=pairs,
                      expected_pairs=3, cov_bp2=cov, visible=visible)
    return result


def accept(db, rows):
    stored = db.execute("SELECT * FROM publication ORDER BY pos").fetchall()
    if stored != rows:
        raise ValueError("publication history differs from source and replay clock")
    probes = 0
    for win in (1, 2):
        for cutoff in sorted({t for row in rows for t in (row[-1]-1, row[-1])}):
            allowed = [r for r in rows if r[1] == win and r[-1] <= cutoff]
            expected_pos = allowed[-1][0] if allowed else None
            if as_of(db, win, cutoff).get("pos") != expected_pos:
                raise ValueError(f"wrong history for {win} at {cutoff}")
            probes += 1
    return {"versions": len(rows), "time_probes": probes,
            "within_4s": sum(r[-1] - r[3] <= 4 for r in rows),
            "within_5s": sum(r[-1] - r[3] <= 5 for r in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    commands = parser.add_subparsers(dest="action", required=True)
    ingest = commands.add_parser("replay")
    ingest.add_argument("log", type=Path)
    ingest.add_argument("--count", type=int)
    query = commands.add_parser("query")
    query.add_argument("window", type=int, choices=(1, 2))
    query.add_argument("cutoff", type=int)
    commands.add_parser("accept").add_argument("log", type=Path)
    args = parser.parse_args()
    if args.action == "replay":
        if args.count is not None and args.count < 0:
            parser.error("--count must be nonnegative")
        rows = schedule(args.log)[:args.count]
        with closing(sqlite3.connect(args.db)) as db:
            db.executescript(SCHEMA)
            decisions = [publish(db, r) for r in rows]
        result = {k: decisions.count(k) for k in ("inserted", "duplicate")}
    else:
        uri = args.db.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            if args.action == "query":
                result = as_of(db, args.window, args.cutoff)
            else:
                result = accept(db, schedule(args.log))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
