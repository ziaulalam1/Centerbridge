"""
Token bucket behavior, and the 429 shed path on the ingestion route.

The route test builds a bare app around the ingestion router instead of
importing app.main, because main's lifespan opens a Postgres pool and starts
the delivery worker. The limiter runs before any database work, so shedding is
observable with no database at all, which is the whole point of placing it
there.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth import verify_api_key
from app.ingestion import router
from app.ratelimit import INGEST_RATE_LIMIT_RPS, TokenBucket, ingest_buckets

SOURCE = {
    "source_id": "test-source",
    "destination_url": "https://example.invalid/hook",
    "rate_limit_rps": 10,
}


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[verify_api_key] = lambda: SOURCE
    ingest_buckets.reset()
    yield TestClient(app)
    ingest_buckets.reset()


def test_fresh_key_starts_full():
    b = TokenBucket()
    assert all(b.acquire("k", 5) for _ in range(5))


def test_rejects_once_drained():
    b = TokenBucket()
    for _ in range(5):
        b.acquire("k", 5)
    assert b.acquire("k", 5) is False


def test_refills_over_time(monkeypatch):
    b = TokenBucket()
    clock = {"t": 1000.0}
    monkeypatch.setattr("app.ratelimit.time.monotonic", lambda: clock["t"])

    for _ in range(5):
        b.acquire("k", 5)
    assert b.acquire("k", 5) is False

    # Half a second at 5 rps is 2.5 tokens, so two more calls succeed and the
    # third does not.
    clock["t"] += 0.5
    assert b.acquire("k", 5) is True
    assert b.acquire("k", 5) is True
    assert b.acquire("k", 5) is False


def test_never_exceeds_one_second_of_tokens(monkeypatch):
    """An idle key must not bank unlimited burst."""
    b = TokenBucket()
    clock = {"t": 1000.0}
    monkeypatch.setattr("app.ratelimit.time.monotonic", lambda: clock["t"])

    b.acquire("k", 5)
    clock["t"] += 3600  # idle an hour
    allowed = sum(1 for _ in range(100) if b.acquire("k", 5))
    assert allowed == 5


def test_keys_are_independent():
    b = TokenBucket()
    for _ in range(5):
        b.acquire("a", 5)
    assert b.acquire("a", 5) is False
    assert b.acquire("b", 5) is True


def test_ingestion_and_delivery_buckets_do_not_share_state():
    """A source_id equal to a destination_url must not drain the other side."""
    from app.ratelimit import delivery_buckets

    ingest_buckets.reset()
    delivery_buckets.reset()
    key = "collision"
    for _ in range(3):
        ingest_buckets.acquire(key, 3)
    assert ingest_buckets.acquire(key, 3) is False
    assert delivery_buckets.acquire(key, 3) is True
    ingest_buckets.reset()
    delivery_buckets.reset()


def _drain(monkeypatch, rate=2):
    """
    Lower the handler's limit, then empty the bucket at that same rate.

    Two things matter here.

    First, app/ingestion.py does `from app.ratelimit import
    INGEST_RATE_LIMIT_RPS`, which binds the value into ingestion's own namespace
    at import time. Patching app.ratelimit.INGEST_RATE_LIMIT_RPS would change
    nothing the handler reads, and the test would pass whether or not the
    limiter worked. Patch the name the handler actually resolves.

    Second, the rate has to be small. At the production default the bucket
    refills a full token roughly every two milliseconds, which is faster than an
    HTTP round-trip, so draining and then calling would race and the request
    would be admitted.
    """
    monkeypatch.setattr("app.ingestion.INGEST_RATE_LIMIT_RPS", rate)
    ingest_buckets.reset()
    for _ in range(rate):
        assert ingest_buckets.acquire(SOURCE["source_id"], rate) is True
    assert ingest_buckets.acquire(SOURCE["source_id"], rate) is False


def test_over_limit_request_gets_429_with_retry_after(client, monkeypatch):
    _drain(monkeypatch)
    resp = client.post("/webhooks/inbound", json={"event": "x"})
    assert resp.status_code == 429
    assert resp.headers.get("Retry-After") == "1"


def test_shed_happens_before_any_database_work(client, monkeypatch):
    """
    A throttled request must not reach get_pool.

    No database exists in this test, and get_pool raises when the pool is
    uninitialized. So a clean 429, rather than a RuntimeError, is the assertion
    that the limiter runs ahead of the database work.
    """
    _drain(monkeypatch)
    resp = client.post("/webhooks/inbound", json={"event": "x"})
    assert resp.status_code == 429
    assert "Rate limit exceeded" in resp.json()["detail"]


def test_under_limit_request_is_not_shed(client, monkeypatch):
    """
    The limiter must not reject a request that is within its allowance.

    A bucket with tokens left admits the request, which then fails on the
    missing database. RuntimeError here is the pass condition: it proves the
    request got past the limiter rather than being silently throttled, which is
    what would make the test above vacuous.
    """
    monkeypatch.setattr("app.ingestion.INGEST_RATE_LIMIT_RPS", 5)
    ingest_buckets.reset()
    with pytest.raises(RuntimeError, match="DB pool is not initialized"):
        client.post("/webhooks/inbound", json={"event": "x"})
