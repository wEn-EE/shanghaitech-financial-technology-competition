"""Offline OIDC authorization-code teaching exchange with a pre-authenticated campus account."""
import base64
import hashlib
import secrets
import sqlite3
import time
from contextlib import closing

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from access import fingerprint, issue

ISSUER = "https://campus.example"
CLIENT = "market-monitor"
CALLBACK = "https://monitor.example/login/callback"
ACCOUNTS = {(ISSUER, "campus-lin"): "lin", (ISSUER, "campus-zhou"): "zhou"}


def random_value():
    return secrets.token_urlsafe(32)


def challenge(verifier):
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class Campus:
    def __init__(self):
        self.signer = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.codes = {}

    def authorize(self, authenticated_subject, client, callback, nonce, proof):
        if (client, callback) != (CLIENT, CALLBACK):
            raise ValueError("unregistered client or callback")
        code = random_value()
        self.codes[code] = (authenticated_subject, nonce, proof, time.time() + 60)
        return code

    def exchange(self, code, verifier, client, callback):
        entry = self.codes.pop(code, None)
        if entry is None or (client, callback) != (CLIENT, CALLBACK):
            raise ValueError("code or registration")
        subject, nonce, expected, deadline = entry
        if time.time() >= deadline or not secrets.compare_digest(challenge(verifier), expected):
            raise ValueError("code expiry or proof")
        now = int(time.time())
        return jwt.encode(dict(iss=ISSUER, sub=subject, aud=CLIENT, iat=now,
                               exp=now + 60, nonce=nonce), self.signer, algorithm="RS256")


def begin(browser_session):
    state, nonce, verifier = random_value(), random_value(), random_value()
    browser_session[state] = (nonce, verifier, time.time() + 60)
    return state, nonce, challenge(verifier)


def finish(db, browser_session, state, code, campus, trusted_key):
    pending = browser_session.pop(state, None)
    if not pending or pending[2] <= time.time():
        raise ValueError("no pending login")
    nonce, verifier, _ = pending
    signed = campus.exchange(code, verifier, CLIENT, CALLBACK)
    claims = jwt.decode(signed, trusted_key, algorithms=["RS256"], issuer=ISSUER,
                        audience=CLIENT, options={"require": ["sub", "iat", "exp", "nonce"]})
    if not secrets.compare_digest(claims["nonce"], nonce):
        raise ValueError("login nonce")
    subject = ACCOUNTS.get((claims["iss"], claims["sub"]))
    if subject is None:
        raise ValueError("account not enrolled")
    return issue(db, subject, int(time.time()) + 300)


if __name__ == "__main__":
    campus = Campus()
    trusted = campus.signer.public_key()  # Provisioned before any browser callback.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sessions(digest PRIMARY KEY,subject,expires)")
        for name in ("lin", "zhou", "unenrolled"):
            browser = {}
            state, nonce, proof = begin(browser)
            code = campus.authorize("campus-" + name, CLIENT, CALLBACK, nonce, proof)
            try:
                token = finish(db, browser, state, code, campus, trusted)
            except ValueError as error:
                assert name == "unenrolled" and str(error) == "account not enrolled"
                print(name, "no local session")
                continue
            assert db.execute("SELECT subject FROM sessions WHERE digest=?",
                              (fingerprint(token),)).fetchone() == (name,)
            try:
                finish(db, browser, state, code, campus, trusted)
            except ValueError as error:
                assert str(error) == "no pending login"
            else:
                raise AssertionError("duplicate callback")
            print(name, "session issued; repeat callback refused")
        assert db.execute("SELECT count(*) FROM sessions").fetchone()[0] == 2
