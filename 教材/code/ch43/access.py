"""Resource-side authorization for the frozen chapter 39 ledger."""
import hashlib
import re
import secrets

from aiohttp import web


def fingerprint(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


def issue(db, subject, expires):
    # Trusted fixture: the identity provider has already verified the subject.
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (fingerprint(token), subject, expires))
    return token


def decimal(value):
    if not re.fullmatch(r"[0-9]{1,19}", value) or int(value) >= 2**63:
        raise ValueError("integer out of range")
    return int(value)


def decide(db, subject, action, value, now):
    if action == "read":
        rows = db.execute("""SELECT h.pos,h.win,h.seen,h.opened FROM history h
            JOIN grants g ON g.win=h.win AND g.subject=? AND g.action='read'
            WHERE h.seen<=? ORDER BY h.pos""", (subject, min(value, now))).fetchall()
        return 200, {"rows": rows}
    if not db.execute("SELECT 1 FROM grants WHERE subject=? AND action='ack'",
                      (subject,)).fetchone():
        return 403, {}
    row = db.execute("""SELECT h.opened FROM history h JOIN grants g ON g.win=h.win
        WHERE h.pos=? AND h.seen<=? AND g.subject=? AND g.action='ack'""",
        (value, now, subject)).fetchone()
    if row is None:
        return 404, {}
    if not row[0]:
        return 409, {}
    db.execute("INSERT INTO receipts VALUES(?,?,?) ON CONFLICT(pos) DO NOTHING",
               (value, subject, now))
    who, when = db.execute("SELECT subject,stamp FROM receipts WHERE pos=?", (value,)).fetchone()
    return 200, {"pos": value, "confirmed_by": who, "confirmed_at": when}


def application(db, clock):
    async def handle(req):
        action = "read" if req.method == "GET" else "ack"
        match = re.fullmatch(r"Bearer ([A-Za-z0-9_-]{43})", req.headers.get("Authorization", ""))
        with db:
            db.execute("BEGIN IMMEDIATE")
            now = clock()
            session = None
            if match:
                session = db.execute("SELECT subject FROM sessions WHERE digest=? AND expires>?",
                                     (fingerprint(match[1]), now)).fetchone()
            subject = session[0] if session else None
            value = None
            status, body = 401, {}
            if subject:
                try:
                    if req.can_read_body:
                        raise ValueError("body")
                    if action == "read":
                        if set(req.query) != {"at"} or len(req.query.getall("at")) != 1:
                            raise ValueError("at")
                        value = decimal(req.query["at"])
                    else:
                        if req.query:
                            raise ValueError("unexpected query")
                        value = decimal(req.match_info["pos"])
                except ValueError:
                    status = 400
                else:
                    status, body = decide(db, subject, action, value, now)
            db.execute("INSERT INTO decisions VALUES(?,?,?,?,?)", (now, subject, action, value, status))
        headers = {"Cache-Control": "no-store"}
        if status == 401:
            headers["WWW-Authenticate"] = "Bearer"
        return web.json_response(body, status=status, headers=headers)

    app = web.Application()
    app.router.add_get("/v1/history", handle, allow_head=False)
    app.router.add_post("/v1/reviews/{pos}", handle)
    return app
