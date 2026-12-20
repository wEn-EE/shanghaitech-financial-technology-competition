"""Optional integration check against a chapter 29 log database."""
import argparse
import asyncio
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from watch import PUB, SEEN, inspect_at, tv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch43"))
import access_lab
from access import decide
from workflow_lab import experiment


def check_sql(work):
    statement = """SELECT p.pos, p.visible, h.seen,
       CASE WHEN h.seen IS NULL THEN 'waiting'
            WHEN h.seen <= p.visible + :limit_s THEN 'on_time'
            ELSE 'late' END AS delivery
FROM feat.publication AS p
LEFT JOIN alert.history AS h
  ON h.pos = p.pos AND h.seen <= :now
WHERE p.visible + :limit_s <= :now
ORDER BY p.pos;"""
    with closing(sqlite3.connect(":memory:", uri=True)) as db:
        for alias, stem in (("feat", "feature"), ("alert", "alert")):
            uri = (work / (stem + ".db")).as_uri() + "?mode=ro"
            db.execute("ATTACH ? AS " + alias, (uri,))
        for t in (86419, 86420, 86422, 86425):
            rows = db.execute(statement, {"now": t, "limit_s": 10}).fetchall()
            due, missed, _, _ = inspect_at(t)
            assert [r[0] for r in rows] == due
            assert [r[0] for r in rows if r[-1] != "on_time"] == missed
        wrong = statement.replace("AND h.seen <= :now", "").replace(
            "WHERE ", "WHERE h.seen <= :now AND ")
        args = {"now": 86422, "limit_s": 10}
        assert len(db.execute(wrong, args).fetchall()) == 4
        print("at 86422", db.execute(statement, args).fetchall())


def replay(root, log):
    stages = {"none": [], "before": [3, 4], "after": [4]}
    for mode, failures in stages.items():
        work = root / mode
        work.mkdir()
        experiment(log, work, mode)
        with closing(sqlite3.connect((work / "feature.db").as_uri()+"?mode=ro", uri=True)) as db:
            pub = db.execute("SELECT pos,win,ver,visible FROM publication ORDER BY pos").fetchall()
            generated = db.execute("SELECT generated,pairs,cov FROM publication ORDER BY pos").fetchall()
            assert [r[:2] for r in generated] == [(185, 1), (190, 3), (245, 3),
                                                   (86407, 3), (86407, 3)]
            assert generated[2][2] == "-11/3" and generated[4][2] == "-510641/30153"
        with closing(sqlite3.connect((work / "alert.db").as_uri()+"?mode=ro", uri=True)) as db:
            seen = dict(db.execute("SELECT pos,seen FROM history"))
            labels = dict(db.execute("SELECT pos,label FROM history"))
        assert pub == PUB
        assert labels == dict(enumerate(["unknown", "clear", "active", "active", "active"]))
        if mode == "after":
            assert seen == SEEN
            check_sql(work)
        assert tv([labels[p] for p in [1, 2]], [labels[p] for p in [3, 4]]) == 1/2
        _, missed, waiting, _ = inspect_at(86420, pub, seen)
        assert missed == waiting == failures
        assert inspect_at(86425, pub, seen)[1:3] == (failures, [])
        print(mode, "deadline misses", missed)
    with closing(sqlite3.connect(":memory:")) as db:
        # The chapter 43 harness reads its fixture path from a module constant.
        original = access_lab.LOG
        try:
            access_lab.LOG = log
            asyncio.run(access_lab.run(root, db))
        finally:
            access_lab.LOG = original
        audit = db.execute("""SELECT action, status, COUNT(*) AS attempts
            FROM decisions GROUP BY action, status ORDER BY action, status""").fetchall()
        assert audit == [("ack", 200, 2), ("ack", 403, 2), ("ack", 404, 1),
                         ("ack", 409, 1), ("read", 200, 3), ("read", 400, 1),
                         ("read", 401, 2)]
        print("requests by operation", audit)
        counts = dict(db.execute("SELECT status,COUNT(*) FROM decisions GROUP BY status"))
        assert counts == {200: 5, 400: 1, 401: 2, 403: 2, 404: 1, 409: 1}
        assert db.execute("SELECT COUNT(*) FROM receipts").fetchone() == (1,)
        print("verified", sum(counts.values()), "decisions")
        # Re-evaluate read scopes directly, without sending extra HTTP requests.
        for subject, expected in (("zhou", [[0, 1, 2], [0, 1, 2, 3], [0, 1, 2, 3, 4]]),
                                  ("lin", [[0, 1], [0, 1, 3], [0, 1, 3]])):
            for t, positions in zip((86419, 86422, 86425), expected, strict=True):
                status, result = decide(db, subject, "read", t, 86500)
                assert status == 200 and [r[0] for r in result["rows"]] == positions
            print(subject, "history", expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, default=access_lab.LOG,
                        help="path to the synthetic log.db generated in chapter 29")
    log = parser.parse_args().log.resolve()
    if not log.is_file():
        parser.error(f"chapter 29 log not found: {log}. Use --log PATH_TO_LOG_DB")
    with TemporaryDirectory() as tmp:
        replay(Path(tmp).resolve(), log)
