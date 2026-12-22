"""Measure concurrent loopback subscriptions through the regular guest endpoint."""
import asyncio
import json
import sys
import time
import httpx
import websockets


async def main(port):
    count = 110
    url = f"127.0.0.1:{port}"
    async with httpx.AsyncClient(base_url="http://" + url, trust_env=False,
                                 limits=httpx.Limits(max_connections=count)) as http:
        replies = await asyncio.gather(*(http.post("/api/guest") for _ in range(count)))
        tokens = [r.raise_for_status().json()["access_token"] for r in replies]
    barrier = asyncio.Barrier(count)

    async def watch(token):
        start = time.perf_counter()
        async with websockets.connect("ws://" + url + "/ws", origin="http://" + url,
                additional_headers={"Authorization":"Bearer " + token}) as ws:
            ready = json.loads(await ws.recv())
            assert ready["type"] == "ready"
            elapsed = 1000 * (time.perf_counter() - start)
            await barrier.wait()
            while True:
                event = json.loads(await ws.recv())
                if event["type"] == "heartbeat":
                    return elapsed

    times = await asyncio.wait_for(asyncio.gather(*(watch(t) for t in tokens)), 45)
    print(json.dumps({"ready": len(times), "heartbeats": len(times), "handshake_to_ready_p95_ms":
                      round(sorted(times)[104], 2)}))


if __name__ == "__main__":
    asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8000))
