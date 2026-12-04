"""Exercise three loopback protocols on the synthetic chapter 36 publication history."""
import asyncio
import sys
import sqlite3
from contextlib import closing, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

import pyarrow as pa
import pyarrow.flight as flight
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch37"))
from boundary_lab import FIELDS, TABLE, apply, export
from report_platform import SCHEMA, as_of, publish, schedule


def integer(text, low, high):
    try:
        value = int(text)
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text="expected decimal integer")
    if str(value) != text or not low <= value <= high:
        raise web.HTTPBadRequest(text="integer outside contract")
    return value


def fields(request, allowed):
    keys = list(request.query)
    if set(keys) - set(allowed) or len(keys) != len(set(keys)):
        raise web.HTTPBadRequest(text="unknown or repeated parameter")


class Reports:
    def __init__(self, db):
        self.db = db
        self.events = export(db)
        self.changed = asyncio.Condition()

    async def append(self, row):
        async with self.changed:
            publish(self.db, row)
            self.events = export(self.db)
            self.changed.notify_all()

    async def window(self, request):
        fields(request, ["at"])
        win = request.match_info["win"]
        if win not in ("1", "2"):
            raise web.HTTPNotFound(text="unknown window")
        at = integer(request.query.get("at"), 0, 2**63 - 1)
        return web.json_response(as_of(self.db, int(win), at))

    async def page(self, request):
        fields(request, ["at", "size", "after", "hi"])
        q = request.query
        at = integer(q.get("at"), 0, 2**63 - 1)
        size = integer(q.get("size", "2"), 1, 10)
        top = max((e["pos"] for e in self.events if e["visible"] <= at), default=-1)
        hi = integer(q.get("hi", str(top)), -1, top)
        after = integer(q.get("after", "-1"), -1, hi)
        items = self.events[after + 1:min(after + size, hi) + 1]
        link = None
        if items and items[-1]["pos"] < hi:
            args = dict(at=at, size=size, after=items[-1]["pos"], hi=hi)
            link = "/v1/reports?" + urlencode(args)
        return web.json_response(dict(items=items, high=hi, next=link))

    async def stream(self, request):
        fields(request, ["after"])
        ack = integer(request.query.get("after", "-1"), -1, len(self.events) - 1)
        sent = ack
        ws = web.WebSocketResponse(max_msg_size=2048)
        await ws.prepare(request)
        await ws.send_json({"ready_after": ack})

        async def pump():
            nonlocal sent
            while True:
                async with self.changed:
                    await self.changed.wait_for(
                        lambda: sent == ack and sent + 1 < len(self.events))
                    sent += 1
                    event = self.events[sent]
                await ws.send_json(event)

        sender = asyncio.create_task(pump())
        try:
            async for msg in ws:
                if msg.type != web.WSMsgType.TEXT:
                    await ws.close(code=1003)
                    break
                if msg.data == "unsubscribe":
                    await ws.close(code=1000)
                    break
                if sent == ack or msg.data != f"ack:{sent}":
                    await ws.close(code=1008, message=b"unexpected ack")
                    break
                async with self.changed:
                    ack = sent
                    self.changed.notify_all()
        finally:
            sender.cancel()
            with suppress(asyncio.CancelledError, ConnectionError):
                await sender
        return ws


ARROW = pa.schema([(k, pa.string() if k in ("schema", "cov_bp2") else pa.int64())
                   for k in FIELDS])
TICKET = b"eq-gold/v1/snapshot/4"


class Snapshot(flight.FlightServerBase):
    def __init__(self, events):
        self.table = pa.Table.from_pylist(events, schema=ARROW)
        super().__init__(("127.0.0.1", 0))

    def do_get(self, context, ticket):
        if ticket.ticket != TICKET:
            raise pa.ArrowInvalid("unknown snapshot")
        return flight.RecordBatchStream(self.table)


def fetch_flight(events):
    with Snapshot(events) as server:
        with flight.connect(("127.0.0.1", server.port)) as client:
            reader = client.do_get(flight.Ticket(TICKET),
                                   options=flight.FlightCallOptions(timeout=5))
            return reader.read_all().to_pylist()


async def demo(log, db, inbox):
    rows = schedule(log)
    db.executescript(SCHEMA)
    inbox.execute(TABLE)
    feed = Reports(db)
    for row in rows[:3]:
        await feed.append(row)
    app = web.Application()
    app.add_routes([web.get("/v1/reports", feed.page),
                    web.get("/v1/windows/{win}", feed.window),
                    web.get("/v1/stream", feed.stream)])
    async with TestClient(TestServer(app, host="127.0.0.1")) as client:
        async def get(path):
            async with client.get(path) as response:
                assert response.status == 200, await response.text()
                return await response.json()

        history = await get("/v1/reports?at=248&size=10")
        for event in history["items"]:
            apply(inbox, event, event["visible"])
        async with client.ws_connect("/v1/stream?after=2") as ws:
            assert await ws.receive_json() == {"ready_after": 2}
            await feed.append(rows[3])
            item = await ws.receive_json()
            assert item["pos"] == 3
            apply(inbox, item, 86420)
            # Disconnect after the local commit, before acknowledging position 3.

        page = await get("/v1/reports?at=86410&size=2")
        frozen = list(page["items"])
        await feed.append(rows[4])  # Same visible second, between page requests.
        while page["next"]:
            page = await get(page["next"])
            frozen.extend(page["items"])
        assert [e["pos"] for e in frozen] == [0, 1, 2, 3]

        async with client.ws_connect("/v1/stream?after=2") as ws:
            assert await ws.receive_json() == {"ready_after": 2}
            replay = []
            for pos in (3, 4):
                item = await ws.receive_json()
                assert item["pos"] == pos
                apply(inbox, item, 86425)
                replay.append(pos)
                await ws.send_str(f"ack:{pos}")
            await ws.send_str("unsubscribe")
            assert (await ws.receive()).data == 1000
        async with client.ws_connect("/v1/stream?after=2") as ws:
            await ws.receive_json()
            assert (await ws.receive_json())["pos"] == 3
            await ws.send_str("ack:4")
            assert (await ws.receive()).data == 1008

        latest = (await get("/v1/reports?at=86410&size=10"))["items"]
        ledger = export(db)
        flight_rows = await asyncio.to_thread(fetch_flight, ledger)
        assert latest == ledger == flight_rows
        single = await get("/v1/reports?at=86410&after=2&size=1")
        assert [e["pos"] for e in single["items"]] == [3]
        last = await get(single["next"])
        assert [e["pos"] for e in last["items"]] == [4] and last["next"] is None
        assert (await get("/v1/reports?at=189"))["items"] == []
        statuses = [(await get(f"/v1/windows/1?at={t}"))["status"]
                    for t in (189, 190, 193)]
        assert statuses == ["not_published", "insufficient", "available"]
        for path, expected in [("/v1/windows/3?at=193", 404),
                               ("/v1/reports?at=193&size=0", 400),
                               ("/v1/reports?at=193&hi=4", 400)]:
            async with client.get(path) as response:
                assert response.status == expected

    decisions = inbox.execute("SELECT pos,seen,opened FROM decision ORDER BY pos").fetchall()
    assert decisions == [(0,190,0), (1,193,0), (2,248,1), (3,86420,1), (4,86425,0)]
    print("frozen / fresh / Flight rows:", len(frozen), len(latest), len(flight_rows))
    print("redelivered suffix:", replay, "window states:", statuses)
    print("durable decisions:", decisions)


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        with closing(sqlite3.connect(Path(folder) / "pub.db")) as pub:
            with closing(sqlite3.connect(Path(folder) / "decision.db")) as dest:
                asyncio.run(asyncio.wait_for(demo(Path(sys.argv[1]), pub, dest), 30))
