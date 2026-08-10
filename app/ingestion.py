import json
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from app.auth import verify_api_key
from app.database import get_pool
from app.ratelimit import INGEST_RATE_LIMIT_RPS, ingest_buckets

router = APIRouter()


@router.post("/webhooks/inbound", status_code=202)
async def inbound_webhook(
    request: Request,
    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
    source: dict = Depends(verify_api_key),
):
    """
    Receive an inbound webhook event.
    - Authenticates via X-Api-Key header.
    - Rate limits per API key, shedding excess with 429 and Retry-After.
    - Deduplicates by (source_id, Idempotency-Key) if header is present.
    - Persists raw payload + headers before returning 202.
    """
    # Shed before doing any work beyond auth: a throttled request costs one key
    # lookup and no parse, no connection, no write. 429 rather than 503 because
    # the caller is over its own limit and should retry; the service is healthy.
    if not ingest_buckets.acquire(source["source_id"], INGEST_RATE_LIMIT_RPS):
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded for this API key",
            headers={"Retry-After": "1"},
        )

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Request body must be valid JSON")

    # Capture forwarded headers (strip hop-by-hop)
    skip = {"host", "content-length", "transfer-encoding", "connection"}
    headers = {k: v for k, v in request.headers.items() if k.lower() not in skip}

    pool = get_pool()
    async with pool.acquire() as conn:
        try:
            row = await conn.fetchrow(
                """
                INSERT INTO events (source_id, idempotency_key, payload, headers)
                VALUES ($1, $2, $3, $4)
                ON CONFLICT (source_id, idempotency_key)
                    WHERE idempotency_key IS NOT NULL
                DO UPDATE SET source_id = EXCLUDED.source_id   -- no-op update
                RETURNING id, (xmax = 0) AS inserted
                """,
                source["source_id"],
                idempotency_key,
                json.dumps(payload),
                json.dumps(headers),
            )
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    if not row["inserted"]:
        return JSONResponse(
            status_code=200,
            content={"status": "duplicate", "event_id": str(row["id"])},
        )

    return JSONResponse(
        status_code=202,
        content={"status": "accepted", "event_id": str(row["id"])},
    )
