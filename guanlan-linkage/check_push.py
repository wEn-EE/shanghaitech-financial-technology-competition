"""Run from the merged project. Only the disposable child receives test ACKs."""
import asyncio
from contextlib import AsyncExitStack
import json
import math
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote

import httpx
import websockets


def p95(samples):
    return round(sorted(samples)[math.ceil(len(samples)*.95)-1], 2)


async def measure(port, password):
    address = f"127.0.0.1:{port}"
    async with AsyncExitStack() as stack:
        admin = await stack.enter_async_context(httpx.AsyncClient(base_url="http://"+address,
                                                                 trust_env=False, timeout=20))
        auth = await admin.post("/api/session", json={"username":"admin", "password":password})
        auth.raise_for_status()
        items = (await admin.get("/api/alerts?limit=12")).raise_for_status().json()["items"]
        assert len(items) == 12 and not any(item["acknowledged_at"] for item in items)

        guests = await stack.enter_async_context(httpx.AsyncClient(base_url='http://'+address, trust_env=False, timeout=20))

        async def connect():
            token = (await guests.post("/api/guest")).raise_for_status().json()["access_token"]
            ws = await stack.enter_async_context(websockets.connect(
                "ws://"+address+"/ws", origin="http://"+address, additional_headers={"Authorization":"Bearer "+token}))
            assert json.loads(await ws.recv())["type"] == "ready"
            return ws

        # Issue guest sessions from a different client to keep the admin cookie private.
        session = auth.json()["access_token"]
        sockets = await asyncio.gather(*(connect() for _ in range(110)))
        headers = {"Authorization":"Bearer "+session}
        delays, after, slowest = [], [], []

        async def receive(ws, key):
            while True:
                event = json.loads(await ws.recv())
                if event["type"]=="ack" and event["data"]["id"]==key:
                    return time.time_ns()

        for item in items:
            key = item["id"]
            watchers = asyncio.gather(*(receive(ws, key) for ws in sockets))
            start = time.time_ns()
            reply = await admin.post("/api/alerts/"+quote(key,safe="")+"/ack",headers=headers)
            reply.raise_for_status()
            commit = int(reply.headers["x-ack-committed-ns"])
            stamps = await asyncio.wait_for(watchers, 10)
            slowest.append((max(stamps)-start)/1e6)
            delays.extend((ts-start)/1e6 for ts in stamps)
            after.extend((ts-commit)/1e6 for ts in stamps)
            await asyncio.sleep(.15)
        print(json.dumps(dict(subscribers=len(sockets), rounds=len(items), received=len(delays),
                              http_ack_to_receipt_p95_ms=p95(delays), commit_to_receipt_p95_ms=p95(after),
                              worst_round_last_receiver_ms=round(max(slowest),2)),indent=2))


def main():
    with tempfile.TemporaryDirectory() as folder, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        password = secrets.token_urlsafe(32)
        root = Path(folder)
        env = dict(os.environ, PORT=str(port), PLATFORM_MODE="local", SERVICE_ROLE="all",
                   SECRET_DIR=folder, ADMIN_PASSWORD=password, JWT_SECRET=secrets.token_urlsafe(32),
                   OPS_DB=str(root/"ops.sqlite"), OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1")
        proc = subprocess.Popen([sys.executable,"-E","-s","-B","-m","tools.local_server"],
                                env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(300):
                if proc.poll() is not None:
                    raise RuntimeError("Child startup failed")
                if (root/"ops.sqlite").exists() and not socket_check(port):
                    break
                time.sleep(.1)
            else:
                raise TimeoutError("Not ready")
            asyncio.run(asyncio.wait_for(measure(port, password), 80))
        finally:
            (root/"shutdown").touch()
            try:
                proc.wait(12)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait()


def socket_check(port):
    with socket.socket() as s:
        s.settimeout(.1)
        return s.connect_ex(("127.0.0.1", port))


if __name__ == "__main__":
    main()
