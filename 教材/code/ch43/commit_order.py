"""Force two SQLite writers to overlap, then inspect the committed business receipt."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event

from access import decide
from access_lab import LOG, admit, prepare


def experiment(path, history, first):
    second = "withdraw" if first == "confirm" else "confirm"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""CREATE TABLE history(pos PRIMARY KEY,win,seen,opened);
            CREATE TABLE grants(subject,win,action);
            CREATE TABLE receipts(pos PRIMARY KEY,subject,stamp);
            INSERT INTO grants VALUES('zhou',2,'ack');""")
        with db:
            db.executemany("INSERT INTO history VALUES(?,?,?,?)", history)
    owns_lock, contention = Event(), Event()

    def writer(action):
        with closing(sqlite3.connect(path, timeout=10)) as db, db:
            if action == second:
                assert owns_lock.wait(10)
                db.execute("PRAGMA busy_timeout=0")
                try:
                    db.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as error:
                    if error.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                        raise
                    contention.set()
                else:
                    raise AssertionError("second writer did not meet first")
                db.execute("PRAGMA busy_timeout=10000")
            db.execute("BEGIN IMMEDIATE")
            if action == first:
                owns_lock.set()
                assert contention.wait(10)
            if action == "withdraw":
                db.execute("DELETE FROM grants WHERE subject='zhou' AND action='ack'")
                return "withdrawn"
            return decide(db, "zhou", "ack", 2, 86500)[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(writer, (first, second)))
    with closing(sqlite3.connect(path)) as db:
        receipts = db.execute("SELECT * FROM receipts").fetchall()
        assert decide(db, "zhou", "ack", 2, 86501)[0] == 403
    expected = [(2, "zhou", 86500)] if first == "confirm" else []
    assert receipts == expected and (200 if expected else 403) in results
    print(first, "first; contention observed;", results, receipts)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        prepare(LOG, root / "seed")
        admit(root / "seed", root / "state")
        with closing(sqlite3.connect((root / "state/current/alert.db").as_uri() + "?mode=ro",
                                     uri=True)) as src:
            history = src.execute("SELECT pos,win,seen,opened FROM history").fetchall()
        for first in ("confirm", "withdraw"):
            experiment(root / (first + ".db"), history, first)
