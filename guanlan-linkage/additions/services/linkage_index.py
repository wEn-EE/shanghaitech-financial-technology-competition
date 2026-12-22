"""Small, replaceable title index. The archive itself stays read-only."""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from . import catalog
from .settings import path


def target():
    return path("MARKET_DB", "data/market.sqlite").with_name("linkage.sqlite")


def signature(con, aliases):
    info = list(map(tuple, con.execute(
        "SELECT id,path,row_count,ingested_at FROM source_file WHERE kind='news' ORDER BY id"
    )))
    terms = {w.upper() for words in aliases.values() for w in words}
    terms.update(r[0].upper() for r in con.execute(
        "SELECT name FROM asset WHERE asset_id IS NOT NULL AND status='ok'"
    ))
    raw = json.dumps([1, info, sorted(terms)], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest(), terms


def attach(con, stamp):
    source = target()
    if not source.is_file():
        return False
    try:
        con.execute("ATTACH DATABASE ? AS headlines", (source.resolve().as_uri() + "?mode=ro&immutable=1",))
        row = con.execute("SELECT stamp FROM headlines.version").fetchone()
        return bool(row and row[0] == stamp)
    except sqlite3.DatabaseError:
        return False


def prepare():
    from .linkage import ALIASES

    dest = target()
    with catalog.db("market") as con:
        stamp, terms = signature(con, ALIASES)
        if attach(con, stamp):
            return
        match = re.compile("|".join(map(re.escape, sorted(terms)))).search
        handle, name = tempfile.mkstemp(dir=dest.parent, prefix=".linkage-", suffix=".sqlite")
        os.close(handle)
        try:
            with closing(sqlite3.connect(name)) as out:
                out.execute("CREATE TABLE version(stamp TEXT)")
                out.execute("INSERT INTO version VALUES(?)", (stamp,))
                out.execute("""CREATE TABLE candidate(available_at TEXT,id INTEGER,
                             PRIMARY KEY(available_at,id)) WITHOUT ROWID""")
                titles = con.execute("""SELECT id,title,available_at FROM document NOT INDEXED
                                      WHERE kind='news' AND available_at IS NOT NULL""")
                out.executemany("INSERT INTO candidate VALUES (?,?)", (
                    (ts, doc_id) for doc_id, title, ts in titles
                    if title and match(title.upper().replace(" ", ""))
                ))
                out.commit()
                print("联动新闻候选条数", out.execute("SELECT count(*) FROM candidate").fetchone()[0])
            os.replace(name, dest)
        finally:
            Path(name).unlink(missing_ok=True)


if __name__ == "__main__":
    prepare()
