from uuid import UUID

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from app.database import get_pool

router = APIRouter(prefix="/admin")


@router.post("/events/{event_id}/replay", status_code=202)
async def replay_event(event_id: UUID):
    """
    Re-queue a dead_lettered or failed event for immediate redelivery.
    Resets attempt_count to 0 and status to 'pending'.
    """
    pool = get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            UPDATE events
            SET status          = 'pending',
                attempt_count   = 0,
                next_attempt_at = now()
            WHERE id = $1
              AND status IN ('dead_lettered', 'failed', 'succeeded')
            RETURNING id, status
            """,
            event_id,
        )

    if row is None:
        raise HTTPException(
            status_code=404,
            detail="Event not found or not in a replayable state "
                   "(must be dead_lettered, failed, or succeeded)",
        )

    return JSONResponse(
        status_code=202,
        content={"status": "queued", "event_id": str(row["id"])},
    )
