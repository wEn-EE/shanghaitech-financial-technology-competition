"""Compare in-process and independent alert consumers on the chapter 36 feed."""
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch36"))
from report_platform import SCHEMA, publish, schedule

FIELDS = ("schema", "pos", "win", "ver", "visible", "pairs", "cov_bp2")
TABLE = """CREATE TABLE IF NOT EXISTS decision (
    pos INTEGER PRIMARY KEY, win INTEGER, ver INTEGER, payload TEXT,
    seen INTEGER, state TEXT, opened INTEGER, UNIQUE(win, ver))"""


def export(db):
    rows = db.execute("SELECT pos,win,ver,visible,pairs,cov FROM publication ORDER BY pos")
    return [dict(zip(FIELDS, ("eq_gold.cov.v1", *r), strict=True)) for r in rows]


def apply(db, event, now):
    schema, pos, win, ver, visible, pairs, cov = (event[k] for k in FIELDS)
    if schema != "eq_gold.cov.v1" or any(type(v) is not int for v in
                                         (pos, win, ver, visible, pairs, now)):
        raise ValueError("schema or integer type")
    if not (pos >= 0 and win in (1, 2) and ver >= 1 and 0 <= visible <= now
            and 0 <= pairs <= 3 and ((pairs < 2) == (cov is None))):
        raise ValueError("domain or clock")
    if cov is not None and not isinstance(cov, str):
        raise ValueError("require exact bp squared value as text")
    value = None if cov is None else Fraction(cov)
    payload = json.dumps([event[k] for k in FIELDS])
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT payload FROM decision WHERE pos=?", (pos,)).fetchone()
        if old:
            if old[0] != payload:
                raise ValueError("same position, different payload")
            return
        last, clock = db.execute("SELECT pos,seen FROM decision ORDER BY pos DESC LIMIT 1"
                                 ).fetchone() or (-1, -1)
        prior, = db.execute("SELECT COALESCE(MAX(ver),0) FROM decision WHERE win=?",
                            (win,)).fetchone()
        if pos != last + 1 or ver != prior + 1 or now < clock:
            raise ValueError("gap or decision clock regression")
        state = "unknown" if value is None else ("active" if value <= -3 else "clear")
        prev = db.execute("""SELECT state FROM decision WHERE win=? AND state!='unknown'
                             ORDER BY ver DESC LIMIT 1""", (win,)).fetchone()
        opened = state == "active" and prev != ("active",)
        db.execute("INSERT INTO decision VALUES (?,?,?,?,?,?,?)",
                   (pos, win, ver, payload, now, state, int(opened)))


def worker(path, batch):
    with closing(sqlite3.connect(path)) as db:
        db.execute(TABLE)
        for event, now in batch:
            apply(db, event, now)


def remote(path, batch):
    subprocess.run([sys.executable, __file__, "worker", str(path)],
                   input=json.dumps(batch), text=True, check=True)


def history(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute("SELECT pos,seen,state,opened FROM decision ORDER BY pos").fetchall()


def demo(log, folder):
    mono, split = folder / "mono.db", folder / "alert.db"
    rows = schedule(log)
    with closing(sqlite3.connect(folder / "publisher.db")) as db:
        db.executescript(SCHEMA)
        for row in rows[:3]:
            publish(db, row)
        first = [(e, e["visible"]) for e in export(db)]
        remote(split, first)
        for row in rows[3:]:
            publish(db, row)
        events = export(db)
    print("publisher / paused consumer:", len(events), len(history(split)))
    worker(mono, [(e, e["visible"]) for e in events])
    remote(split, [(e, 86420) for e in events])  # Restart from position zero.
    before = history(split)
    remote(split, [(e, 86425) for e in events])  # Simulate a lost acknowledgement.
    assert before == history(split)
    assert [(p, s, a) for p, _, s, a in before] == [
        (p, s, a) for p, _, s, a in history(mono)]
    assert [p for p, _, _, a in before if a] == [2, 3]
    print("pos / original decision second / state / opened:", before)
    with closing(sqlite3.connect(split)) as db:
        for event, now in [(dict(events[1], cov_bp2="0"), 86430),
                           (dict(events[-1], pos=6, ver=3), 86430),
                           (events[-1], 86409)]:
            try:
                apply(db, event, now)
            except ValueError as err:
                print("rejected:", err)
            else:
                raise AssertionError("invalid event accepted")
    assert history(split) == before


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        worker(sys.argv[2], json.load(sys.stdin))
    else:
        with TemporaryDirectory() as tmp:
            demo(Path(sys.argv[1]), Path(tmp))
