"""Four service stores, prefix-only features and a crash between two commits."""
import os
import sqlite3
import subprocess
import sys
from contextlib import closing, ExitStack
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch37"))
from boundary_lab import export
from report_platform import SCHEMA, publish, schedule
from window_lab import STARTS, inputs, reference, run

TICKS = [(185, 4), (245, 5), (300, 6), (360, 7)]
RULE = "eq-gold-negative-3.v1"
SOURCE = """
CREATE TABLE quote(asset, minute, rev, price, first_at, PRIMARY KEY(asset,minute,rev));
CREATE TABLE receipt(t, asset, minute, rev, price, result);
"""
STATE = """CREATE TABLE finding(
    pos INTEGER PRIMARY KEY, win, ver, visible, pairs, cov, rule, label, sent DEFAULT 0,
    UNIQUE(win,ver,rule))"""
ALERT = """CREATE TABLE history(
    pos INTEGER PRIMARY KEY, win, ver, visible, pairs, cov, rule, label, seen, opened,
    UNIQUE(win,ver,rule))"""
COLS = "pos,win,ver,visible,pairs,cov,rule,label"


def receive(db, row):
    t, asset, minute, rev, price = row
    key = (asset, minute, rev)
    value = str(price)
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT price FROM quote WHERE asset=? AND minute=? AND rev=?",
                         key).fetchone()
        if old is None:
            db.execute("INSERT INTO quote VALUES(?,?,?,?,?)", (*key, value, t))
            result = "new"
        else:
            result = "duplicate" if old == (value,) else "conflict"
        db.execute("INSERT INTO receipt VALUES(?,?,?,?,?,?)", (*row[:4], value, result))
    return result


def features(source, out):
    versions = dict.fromkeys(STARTS, 0)
    pos = 0
    for cut, visible in [(185, 190), (190, 193), (245, 248), (86407, 86410)]:
        records = source.execute("""SELECT first_at,asset,minute,rev,price FROM quote
                                    WHERE first_at<=? ORDER BY first_at,asset,minute,rev""",
                                 (cut,))
        quotes = [(t, a, m, r, Fraction(p)) for t, a, m, r, p in records]
        history, _, prices = run(quotes, [tick for tick in TICKS if tick[0] <= cut])
        if cut == 86407:
            rows = [(cut, w, *reference(prices, w)) for w in STARTS]
        else:
            rows = [row for row in history if row[0] == cut]
        for t, w, n, cov in rows:
            versions[w] += 1
            publish(out, (pos, w, versions[w], t, n, None if cov is None else str(cov),
                          visible))
            pos += 1


def classify(db, event):
    cov = event["cov_bp2"]
    if event["schema"] != "eq_gold.cov.v1" or not 0 <= event["pairs"] <= 3:
        raise ValueError("schema or coverage")
    if (event["pairs"] < 2) != (cov is None):
        raise ValueError("coverage disagrees with value")
    label = "unknown" if cov is None else ("active" if Fraction(cov) <= -3 else "clear")
    row = (*(event[k] for k in ("pos", "win", "ver", "visible", "pairs")), cov, RULE, label)
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(f"SELECT {COLS} FROM finding WHERE pos=?", row[:1]).fetchone()
        if old is not None:
            if old != row:
                raise ValueError("conflicting state input")
            return
        last, = db.execute("SELECT COALESCE(MAX(pos),-1) FROM finding").fetchone()
        if row[0] != last + 1:
            raise ValueError("state input gap")
        db.execute(f"INSERT INTO finding({COLS}) VALUES(?,?,?,?,?,?,?,?)", row)


def register(db, row, now, fault):
    pos, win, ver, visible, _, _, rule, label = row
    with db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute(f"SELECT {COLS} FROM history WHERE pos=?", (pos,)).fetchone()
        if old is not None:
            if old != row:
                raise ValueError("conflicting alert input")
            return
        last, clock = db.execute("SELECT pos,seen FROM history ORDER BY pos DESC LIMIT 1"
                                 ).fetchone() or (-1, -1)
        if pos != last + 1 or now < max(clock, visible):
            raise ValueError("alert gap or clock")
        prev = db.execute("""SELECT label FROM history WHERE win=? AND rule=? AND
                             label!='unknown' ORDER BY ver DESC LIMIT 1""",
                          (win, rule)).fetchone()
        opened = int(label == "active" and prev != ("active",))
        db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,?,?,?,?)", (*row, now, opened))
        if fault == "before":
            os._exit(73)
    if fault == "after":
        os._exit(73)


def relay(folder, now, fault):
    with closing(sqlite3.connect(folder / "state.db")) as sender:
        with closing(sqlite3.connect(folder / "alert.db")) as dest:
            pending = sender.execute(f"SELECT {COLS} FROM finding WHERE sent=0 ORDER BY pos")
            for row in pending.fetchall():
                register(dest, row, max(now, row[3]), fault if row[0] == 3 else "none")
                with sender:
                    sender.execute("UPDATE finding SET sent=1 WHERE pos=?", row[:1])


def experiment(log, folder, fault):
    with ExitStack() as stack:
        def store(name, schema):
            conn = stack.enter_context(closing(sqlite3.connect(folder / (name + ".db"))))
            conn.executescript(schema)
            return conn
        source, feat = store("source", SOURCE), store("feature", SCHEMA)
        state, alerts = store("state", STATE), store("alert", ALERT)
        quotes = inputs(log)
        outcomes = [receive(source, row) for row in quotes]
        assert outcomes == ["new"] * len(quotes)
        t, a, m, rev, price = quotes[-1]
        retry = receive(source, (t+1, a, m, rev, price))
        conflict = receive(source, (t+2, a, m, rev, price+1))
        assert (retry, conflict) == ("duplicate", "conflict")
        features(source, feat)
        features(source, feat)
        assert feat.execute("SELECT * FROM publication ORDER BY pos").fetchall() == schedule(log)
        events = export(feat)
        for e in events[:3]:
            classify(state, e)
        relay(folder, 0, "none")
        for e in events[3:]:
            classify(state, e)
        for e in events:
            classify(state, e)
        job = subprocess.run([sys.executable, __file__, "relay", str(folder), fault],
                             timeout=20)
        assert job.returncode == (0 if fault == "none" else 73)
        before = alerts.execute("SELECT COUNT(*) FROM history").fetchone()[0]
        waiting = state.execute("SELECT COUNT(*) FROM finding WHERE sent=0").fetchone()[0]
        relay(folder, 86425, "none")
        result = alerts.execute("SELECT pos,seen,opened FROM history ORDER BY pos").fetchall()
        assert [r[2] for r in result] == [0, 0, 1, 1, 0]
        assert [r[1] for r in result] == [190, 193, 248,
            86425 if fault == "before" else 86420, 86420 if fault == "none" else 86425]
        assert (before, waiting) == {"none": (5,0), "before": (3,2), "after": (4,2)}[fault]
        assert state.execute("SELECT COUNT(*) FROM finding WHERE sent=0").fetchone() == (0,)
        counts = source.execute("SELECT result,COUNT(*) FROM receipt GROUP BY result").fetchall()
        print(fault, counts, "interrupted:", before, waiting, "final:", result)


if __name__ == "__main__":
    if sys.argv[1] == "relay":
        relay(Path(sys.argv[2]), 86420, sys.argv[3])
    else:
        for mode in ("none", "before", "after"):
            with TemporaryDirectory() as tmp:
                experiment(Path(sys.argv[1]), Path(tmp), mode)
