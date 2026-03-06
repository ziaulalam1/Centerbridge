import hashlib
from fastapi import Header, HTTPException, status

from app.database import get_pool


async def verify_api_key(x_api_key: str = Header(...)) -> dict:
    """
    Validate the X-Api-Key header against hashed keys in the DB.
    Returns the api_keys row on success.
    """
    pool = get_pool()
    key_hash = hashlib.sha256(x_api_key.encode()).hexdigest()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT source_id, destination_url, rate_limit_rps
            FROM api_keys
            WHERE key_hash = $1 AND revoked_at IS NULL
            """,
            key_hash,
        )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or revoked API key",
        )
    return dict(row)
