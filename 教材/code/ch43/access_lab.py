"""Run scoped history and review requests over certificate-verified loopback TLS."""
import asyncio
from contextlib import closing
from datetime import datetime, timedelta, timezone
from ipaddress import ip_address
from pathlib import Path
import sqlite3
import ssl
import sys
from tempfile import TemporaryDirectory

from aiohttp import ClientSession, ClientConnectorCertificateError
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from access import application, fingerprint, issue

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ch41"))
from replica_lab import LOG, admit, prepare


def contexts(root):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "chapter43")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]),
                           critical=False).sign(key, hashes.SHA256()))
    public, private = root / "server.pem", root / "server.key"
    public.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                        serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(public, private)
    client = ssl.create_default_context(cafile=str(public))
    server.minimum_version = client.minimum_version = ssl.TLSVersion.TLSv1_3
    return server, client


async def run(root, db):
    seed, state = root / "seed", root / "state"
    prepare(LOG, seed)
    admit(seed, state)
    source = (state / "current/alert.db").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(source, uri=True)) as src:
        rows = src.execute("SELECT pos,win,seen,opened FROM history ORDER BY pos").fetchall()
    db.executescript("""CREATE TABLE history(pos INTEGER PRIMARY KEY,win,seen,opened);
        CREATE TABLE grants(subject,win,action,PRIMARY KEY(subject,win,action));
        CREATE TABLE sessions(digest TEXT PRIMARY KEY,subject,expires);
        CREATE TABLE receipts(pos INTEGER PRIMARY KEY,subject,stamp);
        CREATE TABLE decisions(stamp,subject,action,value,status);""")
    with db:
        db.executemany("INSERT INTO history VALUES(?,?,?,?)", rows)
        db.executemany("INSERT INTO grants VALUES(?,?,?)", [
            ("lin",1,"read"), ("zhou",1,"read"), ("zhou",2,"read"), ("zhou",2,"ack")])
    now = 86500
    lin, zhou = (issue(db, s, 86510) for s in ("lin", "zhou"))
    service, trust = contexts(root)
    server = TestServer(application(db, lambda: now), scheme="https")
    await server.start_server(ssl=service)
    try:
        async with ClientSession() as client:
            path = "/v1/history?at=86422"
            try:
                async with client.get(server.make_url(path)):
                    raise AssertionError("untrusted certificate accepted")
            except ClientConnectorCertificateError:
                print("untrusted certificate rejected")
            async def call(method, route, token, expected):
                async with client.request(method, server.make_url(route), ssl=trust,
                        headers={"Authorization": "Bearer " + token}) as response:
                    assert response.status == expected, (route, response.status)
                    return await response.json()
            for key, expected in ((lin, [0,1,3]), (zhou, [0,1,2,3])):
                body = await call("GET", path, key, 200)
                assert body["rows"] == [list(r) for r in rows if r[0] in expected]
                print("visible", [r[0] for r in body["rows"]])
            await call("GET", "/v1/history?at=1&at=2", lin, 400)
            await call("POST", "/v1/reviews/2", lin, 403)
            await call("POST", "/v1/reviews/3", zhou, 404)
            await call("POST", "/v1/reviews/4", zhou, 409)
            first = await call("POST", "/v1/reviews/2", zhou, 200)
            now += 1
            assert await call("POST", "/v1/reviews/2", zhou, 200) == first
            with db:
                db.execute("DELETE FROM grants WHERE subject='zhou' AND action='ack'")
            await call("POST", "/v1/reviews/2", zhou, 403)
            await call("GET", path, zhou, 200)
            with db:
                db.execute("DELETE FROM sessions WHERE digest=?", (fingerprint(zhou),))
            await call("GET", path, zhou, 401)
            now = 86510
            await call("GET", path, lin, 401)
            assert db.execute("SELECT * FROM receipts").fetchall() == [(2,"zhou",86500)]
            print("receipt", first)
            print("audit", db.execute("SELECT status,count(*) FROM decisions GROUP BY status ORDER BY status").fetchall())
    finally:
        await server.close()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        asyncio.run(run(Path(tmp).resolve(), db))
