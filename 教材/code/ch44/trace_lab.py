"""Trace an authorized review and its retry over loopback HTTPS."""
import asyncio
import json
import re
import secrets
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from prometheus_client import CollectorRegistry, Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch43"))
from access import application, issue
from access_lab import contexts


def ident(size):
    while True:
        value = secrets.token_hex(size)
        if int(value, 16):
            return value


def context(header):
    # The lab's trusted sender emits version 00 and sets the sampled flag.
    m = re.fullmatch(r"00-([0-9a-f]{32})-([0-9a-f]{16})-01", header)
    if m and int(m[1], 16) and int(m[2], 16):
        return m[1], m[2]
    return ident(16), None


async def run(root, db):
    db.executescript("""
        CREATE TABLE sessions(digest TEXT PRIMARY KEY,subject,expires);
        CREATE TABLE history(pos INTEGER PRIMARY KEY,win,seen,opened);
        CREATE TABLE grants(subject,win,action);
        CREATE TABLE receipts(pos INTEGER PRIMARY KEY,subject,stamp);
        CREATE TABLE decisions(stamp,subject,action,value,status);
        INSERT INTO history VALUES(2,2,248,1);
        INSERT INTO grants VALUES('zhou',2,'ack');
    """)
    key = issue(db, "zhou", 86510)
    registry = CollectorRegistry()
    calls = Counter("review_requests", "Completed handler calls",
                    ["route", "status"], registry=registry)
    records = []
    route = "/v1/reviews/{pos}"

    @web.middleware
    async def observe(request, handler):
        trace, parent = context(request.headers.get("traceparent", ""))
        span, start = ident(8), time.perf_counter_ns()
        response = await handler(request)
        elapsed = time.perf_counter_ns() - start
        name = request.match_info.route.resource.canonical
        calls.labels(name, str(response.status)).inc()
        records.append(dict(event="handler.return", route=name, status=response.status,
                            trace_id=trace, parent_id=parent, span_id=span,
                            time_ns=time.time_ns(), duration_ns=elapsed))
        return response

    now = 86500
    app = application(db, lambda: now)
    app.middlewares.append(observe)
    tls, trust = contexts(root)
    server = TestServer(app, scheme="https")
    await server.start_server(ssl=tls, access_log=None)
    trace, parents, replies = ident(16), [], []
    try:
        async with ClientSession() as client:
            for now in (86500, 86501):
                parents.append(ident(8))
                headers = {"Authorization": "Bearer " + key,
                           "traceparent": f"00-{trace}-{parents[-1]}-01"}
                async with client.post(server.make_url("/v1/reviews/2"), ssl=trust,
                                       headers=headers) as response:
                    assert response.status == 200
                    replies.append(await response.json())
    finally:
        await server.close()
    assert replies[0] == replies[1]
    assert {r["trace_id"] for r in records} == {trace}
    assert [r["parent_id"] for r in records] == parents
    assert len({r["span_id"] for r in records} | set(parents)) == 4
    assert key not in json.dumps(records)
    count = registry.get_sample_value("review_requests_total",
                                      {"route": route, "status": "200"})
    receipts = db.execute("SELECT pos,stamp FROM receipts").fetchall()
    assert count == len(records) == 2 and receipts == [(2, 86500)]
    for r in records:
        print(json.dumps(r, sort_keys=True))
    print("requests", int(count), "receipts", receipts)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        asyncio.run(run(Path(tmp).resolve(), db))
