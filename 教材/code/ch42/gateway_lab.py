"""A real loopback gateway and two chapter 40 HTTP processes; deterministic quota time."""
import asyncio
from contextlib import ExitStack
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory

from aiohttp import ClientSession, ClientTimeout, web
from aiohttp.test_utils import TestServer

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "ch41"))
from replica_lab import LOG, admit, prepare, serve
from gate import ROWS, TIMES
from gateway import Control, Gateway


async def run(root):
    seed = root / "seed"
    prepare(LOG, seed)
    for peer in ("A", "B"):
        admit(seed, root / peer)
    mounts = {name: root / name for name in ("k1", "k2")}
    for path in mounts.values():
        path.write_bytes(secrets.token_hex(32).encode())
    keys = {name: path.read_text("ascii") for name, path in mounts.items()}
    defaults = {"peers": ["A"], "key_ref": "k1"}
    env = {"peers": ["A", "B"]}
    db = root / "changes.db"
    with ExitStack() as stack:
        control = Control(db, mounts, ("A", "B"))
        stack.callback(control.db.close)
        def publish(base, patch, why):
            return control.publish(base, defaults, env, patch, "lab", why)
        assert publish(0, {}, "initial") == "accept"
        a = stack.enter_context(serve(root / "A"))
        b_stack = stack.enter_context(ExitStack())
        b = b_stack.enter_context(serve(root / "B"))
        now = 0
        async with (ClientSession(timeout=ClientTimeout(total=10)) as client,
                    ClientSession(timeout=ClientTimeout(total=4)) as upstream):
            gw = Gateway(control, lambda: now, upstream)
            gw.renew("A", a, 12000)
            gw.renew("B", b, 20000)
            async with TestServer(gw.application(), host="127.0.0.1") as server:
                async def ask(path="/v1/history?at=86419", key="k1", method="GET"):
                    async with client.request(method, server.make_url(path),
                            headers={"Authorization": "Bearer " + keys[key]}) as r:
                        body = await r.json() if r.status == 200 else {}
                        return r.status, dict(r.headers), body

                codes, chosen = [], []
                for now in (0, 0, 0, 0, 250, 500, 500, 1000):
                    code, h, body = await ask()
                    codes.append(code)
                    if code == 200:
                        chosen.append(h["X-Lab-Backend"])
                        assert body["rows"] == [list(row) for row in ROWS[:3]]
                    else:
                        assert h["Retry-After"] == "1"
                print("burst", codes, "peers", chosen)
                assert codes == [200, 200, 200, 429, 429, 200, 429, 200]
                assert chosen == ["A", "B", "A", "B", "A"]

                entered, resume = asyncio.Event(), asyncio.Event()
                async def pause():
                    gw.after_choose = None
                    entered.set()
                    await resume.wait()
                now = 2500
                assert (await ask())[1]["X-Lab-Backend"] == "B"
                now = 3000
                gw.after_choose = pause
                old = asyncio.create_task(ask())
                await asyncio.wait_for(entered.wait(), timeout=2)
                try:
                    assert publish(1, {"peers": ["B"], "key_ref": "k2"}, "rotate") == "accept"
                    assert publish(1, {}, "late publisher") == "stale base"
                    assert publish(2, {"key_ref": "unavailable"}, "bad candidate") == "key reference"
                    assert (await ask())[0] == 401
                    new = await ask(key="k2")
                finally:
                    resume.set()
                previous = await old
                assert (previous[0], previous[1]["X-Policy-Epoch"]) == (200, "1")
                assert (new[0], new[1]["X-Policy-Epoch"]) == (200, "2")
                assert previous[1]["X-Lab-Backend"] == "A" and new[1]["X-Lab-Backend"] == "B"
                assert previous[2] == new[2]
                print("overlap", "old=1/A", "new=2/B")
                assert publish(2, {"key_ref": "k2"}, "restore pool; retain new key") == "accept"
                assert (await ask(key="k2"))[0] == 200
                assert (await ask(key="k2"))[0] == 429
                results = []
                for at in TIMES:
                    now += 500
                    code, h, body = await ask(f"/v1/history?at={at}", "k2")
                    assert code == 200 and h["X-Policy-Epoch"] == "3"
                    assert body == {"at": at, "rows": [list(r) for r in ROWS if r[1] <= at]}
                    results.append(len(body["rows"]))
                print("epoch 3 historical counts", results)
                assert (await ask("/v1/history", "k2"))[0] == 400
                assert (await ask("/v1/history?at=1&at=2", "k2"))[0] == 400
                assert (await ask("/history?at=86419", "k2"))[0] == 404
                assert (await ask(key="k2", method="POST"))[0] == 405

                now = 12000
                only = await ask(key="k2")
                assert only[1]["X-Lab-Backend"] == "B"
                b_stack.close()
                failed = await ask(key="k2")
                now = 20000
                empty = await ask(key="k2")
                gw.renew("A", a, 5000)
                back = await ask(key="k2")
                assert (failed[0], empty[0], back[0]) == (502, 503, 200)
                print("membership", "B", failed[0], empty[0], back[0])
                release_slow = asyncio.Event()
                async def slow_history(request):
                    await release_slow.wait()
                    return web.json_response({"rows": []})
                slow_app = web.Application()
                slow_app.router.add_get("/history", slow_history)
                async with TestServer(slow_app, host="127.0.0.1") as slow:
                    gw.renew("A", str(slow.make_url("/")).rstrip("/"), 5000)
                    try:
                        assert (await ask(key="k2"))[0] == 504
                        print("upstream deadline", 504)
                    finally:
                        release_slow.set()
        rows = control.db.execute("SELECT base,epoch,result FROM changes ORDER BY seq").fetchall()
        print("change log", rows)
        assert [r[2] for r in rows] == ["accept", "accept", "stale base", "key reference", "accept"]
        restored = Control(db, mounts, ("A", "B"))
        stack.callback(restored.db.close)
        assert restored.active == control.active
        print("reloaded epoch", restored.active.epoch)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        asyncio.run(run(Path(tmp).resolve()))
