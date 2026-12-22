import asyncio
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from services import catalog, security, viewer_limits, subscriptions
from services.app import app
from src.social_time import available


def test_collection_is_required_for_the_archived_version():
    published = "2024-10-10T10:00:00"
    meta = dict(first_collected_at="2024/10/11 03:04:05",
                last_snapshot_at="2024/10/11 11:04:05",
                updated_at="2024/10/11 12:00:00")
    assert available(published, meta) == "2024-10-11T04:00:00"
    assert available("2025-01-01T00:00:00", meta) == "2025-01-01T00:00:00"
    assert available(published, {}) is None
    assert available(published, {**meta, "updated_at": "invalid"}) is None


def test_snapshot_counts_follow_collection():
    end = catalog.state()["decision_time"]
    with catalog.db("market") as db:
        count = db.execute("SELECT COUNT(*) FROM document WHERE kind='social' AND available_at<=?", (end,)).fetchone()[0]
    with catalog.db("research") as db:
        total = db.execute("SELECT SUM(json_extract(features_json,'$.social_count')) FROM context_daily").fetchone()[0]
    assert total == count == 0  # Frozen 2.2.1 collection started after the last decision.


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPS_DB", str(tmp_path / "ops.sqlite"))
    monkeypatch.setenv("SECRET_DIR", str(tmp_path / "keys"))
    security.window.clear()
    with TestClient(app) as c:
        yield c
    security.window.clear()


def test_proof_obeys_cutoff_and_requires_session(client):
    root = "/api/context/linkage/"
    news = root + "article/456043"
    stamp = {"as_of": "2025-04-07T12:14:20"}
    assert client.get(news, params=stamp).status_code == 401
    client.post("/api/guest").raise_for_status()
    assert client.get(news, params={"as_of": "2025-04-07T12:14:19"}).status_code == 404
    assert client.get(news, params=stamp).json()["path"]
    query = dict(a="SPX.GI", b="000300.SH", start="2025-04-03", end="2025-04-07")
    assert client.get(root+"quotes", params={**query, **stamp}).status_code == 404
    query.update(as_of="2025-04-08T06:00:00")
    items = client.get(root+"quotes", params=query).json()["items"]
    assert len(items) == 4
    assert all(i["available_at"] <= query["as_of"] and i["path"] for i in items)


def test_configured_limits_apply_even_on_cache_hits(client, monkeypatch):
    monkeypatch.setenv("GUEST_RPM", "1")
    monkeypatch.setenv("VIEWER_RPM", "1")
    with patch("services.security.time.time", return_value=__import__("time").time()):
        client.post("/api/guest").raise_for_status()
        assert client.post("/api/guest").status_code == 429
        url = "/api/context/linkage?as_of=2025-04-08T06:00:00"
        assert client.get(url).status_code == 200
        assert client.get(url).status_code == 429
        assert client.post("/api/session", json={"username":"admin","password":"bad"}).status_code == 401


def test_admin_and_guest_limits(monkeypatch):
    for key in ["AUTH_RPM", "GUEST_RPM", "API_RPM", "VIEWER_WS_RPM", "VIEWER_RPM"]:
        monkeypatch.delenv(key, raising=False)
    assert viewer_limits.login_quota("/api/session", "test") == ("auth:test", 30)
    assert viewer_limits.login_quota("/api/guest", "test") == ("guest:test", 150)
    assert viewer_limits.socket_quota({"role":"viewer"}) >= 110
    assert viewer_limits.socket_quota({"role":"admin"}) == 60


def test_polling_shares_concurrent_reads_only():
    calls = []
    def read(cursor):
        calls.append(cursor)
        return [cursor]
    async def example():
        pending = {}
        run = subscriptions.poll
        assert await asyncio.gather(*(run(pending, 1, 4, read) for _ in range(20))) == [[4]]*20
        assert calls == [4]
        await asyncio.gather(run(pending, 1, 4, read), run(pending, 2, 4, read))
        assert calls == [4,4,4]
    asyncio.run(example())
