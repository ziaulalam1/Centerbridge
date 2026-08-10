"""
Async delivery worker.

- Polls for pending/failed events whose next_attempt_at is due.
- POSTs each event's payload to its source's destination_url.
- Exponential backoff: delay = min(2^attempt * base_delay, max_delay).
- Dead-letters after MAX_ATTEMPTS failures.
- Per-destination rate limiting via a simple token-bucket.
- Writes an append-only row to delivery_attempts on every outcome.
"""

import asyncio
import json
import logging

import httpx

from app.database import get_pool
from app.ratelimit import delivery_buckets

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 10
BASE_DELAY = 2      # seconds
MAX_DELAY = 600     # 10 minutes
POLL_INTERVAL = 5   # seconds between worker sweeps
BATCH_SIZE = 50

def _acquire_token(destination_url: str, rate_limit_rps: int) -> bool:
    """Per-destination delivery limit. Returns True if the POST may proceed."""
    return delivery_buckets.acquire(destination_url, rate_limit_rps)


def next_retry_delay(attempt_no: int) -> int:
    """
    Seconds to wait before retry number attempt_no, capped at MAX_DELAY.

    attempt_no is 1-based: the delay after the first failed attempt is
    BASE_DELAY * 2, not BASE_DELAY. The schedule doubles until it reaches the
    cap and stays there, so an event that keeps failing is retried at most
    every MAX_DELAY seconds until MAX_ATTEMPTS dead-letters it.
    """
    return min(BASE_DELAY * (2 ** attempt_no), MAX_DELAY)


async def _attempt_delivery(conn, event: dict) -> None:
    event_id = event["id"]
    attempt_no = event["attempt_count"] + 1
    destination_url = event["destination_url"]
    rate_limit_rps = event["rate_limit_rps"]

    if not _acquire_token(destination_url, rate_limit_rps):
        # Rate limited — reschedule shortly without counting as an attempt
        await conn.execute(
            "UPDATE events SET status = 'failed', next_attempt_at = now() + interval '1 second' WHERE id = $1",
            event_id,
        )
        return

    payload = event["payload"]
    headers = {"Content-Type": "application/json", "X-Webhook-Event-Id": str(event_id)}

    response_status = None
    response_body = None
    error_detail = None
    outcome = "failed"

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(destination_url, content=json.dumps(payload), headers=headers)
        response_status = resp.status_code
        response_body = resp.text[:4096]
        if 200 <= resp.status_code < 300:
            outcome = "succeeded"
    except Exception as exc:
        error_detail = str(exc)

    if outcome == "succeeded":
        new_status = "succeeded"
        next_attempt_sql = "now()"
    elif attempt_no >= MAX_ATTEMPTS:
        new_status = "dead_lettered"
        outcome = "dead_lettered"
        next_attempt_sql = "now()"
    else:
        delay = next_retry_delay(attempt_no)
        new_status = "failed"
        next_attempt_sql = f"now() + interval '{delay} seconds'"

    async with conn.transaction():
        await conn.execute(
            f"""
            UPDATE events
            SET status = $1,
                attempt_count = $2,
                next_attempt_at = {next_attempt_sql}
            WHERE id = $3
            """,
            new_status,
            attempt_no,
            event_id,
        )
        await conn.execute(
            """
            INSERT INTO delivery_attempts
                (event_id, attempt_number, destination_url, response_status,
                 response_body, error_detail, outcome)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            """,
            event_id,
            attempt_no,
            destination_url,
            response_status,
            response_body,
            error_detail,
            outcome,
        )

    logger.info(
        "event=%s attempt=%d outcome=%s http_status=%d",
        event_id,
        attempt_no,
        outcome,
        response_status or 0,
    )


async def _deliver_one(pool, event: dict) -> None:
    async with pool.acquire() as conn:
        await _attempt_delivery(conn, event)


async def delivery_worker() -> None:
    """Background task: continuously polls for deliverable events."""
    logger.info("Delivery worker started")
    pool = get_pool()

    while True:
        try:
            async with pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT
                        e.id, e.payload, e.attempt_count,
                        k.destination_url, k.rate_limit_rps
                    FROM events e
                    JOIN api_keys k ON k.source_id = e.source_id
                    WHERE e.status IN ('pending', 'failed')
                      AND e.next_attempt_at <= now()
                    ORDER BY e.next_attempt_at
                    LIMIT $1
                    FOR UPDATE OF e SKIP LOCKED
                    """,
                    BATCH_SIZE,
                )
                if rows:
                    ids = [r["id"] for r in rows]
                    await conn.execute(
                        "UPDATE events SET status = 'delivering' WHERE id = ANY($1::uuid[])",
                        ids,
                    )

            if rows:
                await asyncio.gather(*[_deliver_one(get_pool(), dict(r)) for r in rows])

        except Exception as exc:
            logger.exception("Worker sweep error: %s", exc)

        await asyncio.sleep(POLL_INTERVAL)
