"""One event-loop gateway, trusted control calls, versioned secret files and SQLite audit."""
import asyncio
from dataclasses import dataclass, field
import hmac
import json
import re
import sqlite3

from aiohttp import ClientError, web

from bucket import Bucket


@dataclass(frozen=True)
class Policy:
    epoch: int
    peers: tuple
    key_ref: str
    key: bytes = field(repr=False)


class Control:
    def __init__(self, db_path, secrets, known):
        self.db = sqlite3.connect(db_path)
        self.db.execute("""CREATE TABLE IF NOT EXISTS changes
            (seq INTEGER PRIMARY KEY, base INTEGER, epoch INTEGER, result TEXT,
             config TEXT, actor TEXT, reason TEXT)""")
        self.secrets = secrets
        self.known = frozenset(known)
        self.active = None
        row = self.db.execute("""SELECT epoch,config FROM changes WHERE result='accept'
                                 ORDER BY seq DESC LIMIT 1""").fetchone()
        if row:
            self.active = self.compile(row[0], json.loads(row[1]))

    def compile(self, epoch, config):
        if set(config) != {"peers", "key_ref"}:
            raise ValueError("fields")
        peers, ref = config["peers"], config["key_ref"]
        if not isinstance(peers, list) or not peers or not all(
                isinstance(p, str) and p in self.known for p in peers):
            raise ValueError("peers")
        if len(set(peers)) != len(peers):
            raise ValueError("duplicate peer")
        if not isinstance(ref, str) or ref not in self.secrets:
            raise ValueError("key reference")
        key = self.secrets[ref].read_bytes()
        if not re.fullmatch(rb"[0-9a-f]{64}", key):
            raise ValueError("key format")
        return Policy(epoch, tuple(peers), ref, key)

    def publish(self, base, defaults, environment, release, actor, reason):
        config = defaults | environment | release
        current = self.active.epoch if self.active else 0
        candidate = None
        try:
            if base != current:
                raise ValueError("stale base")
            candidate = self.compile(current + 1, config)
            result = "accept"
        except (ValueError, OSError) as exc:
            result = str(exc) if isinstance(exc, ValueError) else "key unavailable"
        # Persist only validated fields for accepted releases; no rejected raw input.
        encoded = json.dumps(config, sort_keys=True) if candidate else None
        epoch = candidate.epoch if candidate else current
        with self.db:
            self.db.execute("INSERT INTO changes VALUES(NULL,?,?,?,?,?,?)",
                            (base, epoch, result, encoded, actor, reason))
        if candidate:
            self.active = candidate
        return result


class Gateway:
    def __init__(self, control, clock, session):
        self.control, self.clock, self.session = control, clock, session
        self.registry = {}
        self.cursor = 0
        self.bucket = Bucket(3, 2, clock())
        self.after_choose = None  # Optional experiment barrier, never set by a client.

    def renew(self, name, url, ttl_ms):
        if name not in self.control.known or ttl_ms <= 0:
            raise ValueError("registration")
        self.registry[name] = (url, self.clock() + ttl_ms)

    async def history(self, request):
        view = self.control.active
        if view is None:
            raise web.HTTPServiceUnavailable()
        headers = {"X-Policy-Epoch": str(view.epoch), "Cache-Control": "no-store"}
        supplied = request.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(supplied, b"Bearer " + view.key):
            raise web.HTTPUnauthorized(headers={**headers, "WWW-Authenticate": "Bearer"})
        values = request.query.getall("at", [])
        if (set(request.query) != {"at"} or len(values) != 1 or
                not re.fullmatch(r"[0-9]{1,19}", values[0]) or int(values[0]) >= 2**63):
            raise web.HTTPBadRequest(headers=headers)
        at = int(values[0])
        now = self.clock()
        live = [p for p in view.peers if p in self.registry and now < self.registry[p][1]]
        if not live:
            raise web.HTTPServiceUnavailable(headers=headers)
        allowed, wait = self.bucket.take(now)
        if not allowed:
            headers["Retry-After"] = str((wait + 999) // 1000)
            raise web.HTTPTooManyRequests(headers=headers)
        peer = live[self.cursor % len(live)]
        self.cursor += 1
        url = self.registry[peer][0] + "/history"
        headers["X-Lab-Backend"] = peer
        if self.after_choose:
            await self.after_choose()
        try:
            async with self.session.get(url, params={"at": at}, allow_redirects=False) as r:
                if r.status != 200:
                    raise web.HTTPBadGateway(headers=headers)
                body = await r.json()
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(headers=headers)
        except (ClientError, ValueError):
            raise web.HTTPBadGateway(headers=headers)
        return web.json_response(body, headers=headers)

    def application(self):
        app = web.Application()
        app.router.add_get("/v1/history", self.history, allow_head=False)
        return app
