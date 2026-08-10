"""
Idempotency round-trip against a real database.

The dedup guarantee is the service's central claim: a source that retries a
webhook under network uncertainty must not cause a second delivery. That
guarantee lives in one UNIQUE partial index plus one ON CONFLICT clause, and
neither can be exercised without Postgres, so these tests are integration tests
and skip when DATABASE_URL is unset.

Run them with the stack up:
    docker compose up -d
    DATABASE_URL=postgresql://webhook:webhook@localhost:5432/webhook_relay \\
        pytest tests/test_idempotency.py -v
"""

import hashlib
import os
import uuid

import pytest

DATABASE_URL = os.environ.get("DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="DATABASE_URL is not set; idempotency needs a real Postgres",
)

RAW_KEY = "test-key-idempotency"
SOURCE_ID = "test-source-idempotency"
DESTINATION = "https://example.invalid/hook"


@pytest.fixture
async def pool():
    import asyncpg

    from app import database

    p = await asyncpg.create_pool(DATABASE_URL, min_size=1, max_size=2)
    database._pool = p

    key_hash = hashlib.sha256(RAW_KEY.encode()).hexdigest()
    async with p.acquire() as conn:
        await conn.execute("DELETE FROM events WHERE source_id = $1", SOURCE_ID)
        await conn.execute("DELETE FROM api_keys WHERE source_id = $1", SOURCE_ID)
        await conn.execute(
            """
            INSERT INTO api_keys (source_id, key_hash, destination_url, rate_limit_rps)
            VALUES ($1, $2, $3, 10)
            """,
            SOURCE_ID,
            key_hash,
            DESTINATION,
        )

    yield p

    async with p.acquire() as conn:
        await conn.execute("DELETE FROM events WHERE source_id = $1", SOURCE_ID)
        await conn.execute("DELETE FROM api_keys WHERE source_id = $1", SOURCE_ID)
    await p.close()
    database._pool = None


@pytest.fixture
def client(pool):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.ingestion import router
    from app.ratelimit import ingest_buckets

    app = FastAPI()
    app.include_router(router)
    ingest_buckets.reset()
    return TestClient(app)


def _post(client, idem_key, body):
    return client.post(
        "/webhooks/inbound",
        json=body,
        headers={"X-Api-Key": RAW_KEY, "Idempotency-Key": idem_key},
    )


@pytest.mark.anyio
async def test_replay_with_same_key_is_deduplicated(client, pool):
    idem = str(uuid.uuid4())
    body = {"order_id": 1, "amount": 100}

    first = _post(client, idem, body)
    second = _post(client, idem, body)

    assert first.status_code == 202
    assert first.json()["status"] == "accepted"

    assert second.status_code == 200
    assert second.json()["status"] == "duplicate"

    # Same event, not a second one wearing the same key.
    assert first.json()["event_id"] == second.json()["event_id"]

    async with pool.acquire() as conn:
        count = await conn.fetchval(
            "SELECT count(*) FROM events WHERE source_id = $1 AND idempotency_key = $2",
            SOURCE_ID,
            idem,
        )
    assert count == 1, "a retried webhook created a second row"


@pytest.mark.anyio
async def test_different_keys_are_distinct_events(client, pool):
    body = {"order_id": 2, "amount": 200}
    a = _post(client, str(uuid.uuid4()), body)
    b = _post(client, str(uuid.uuid4()), body)

    assert a.status_code == 202 and b.status_code == 202
    assert a.json()["event_id"] != b.json()["event_id"]


@pytest.mark.anyio
async def test_missing_idempotency_key_is_never_deduplicated(client, pool):
    """
    The unique index is partial, WHERE idempotency_key IS NOT NULL, so callers
    that send no key get at-least-once semantics rather than silent merging.
    Two identical bodies with no key must produce two events.
    """
    body = {"order_id": 3, "amount": 300}
    a = client.post("/webhooks/inbound", json=body, headers={"X-Api-Key": RAW_KEY})
    b = client.post("/webhooks/inbound", json=body, headers={"X-Api-Key": RAW_KEY})

    assert a.status_code == 202 and b.status_code == 202
    assert a.json()["event_id"] != b.json()["event_id"]
