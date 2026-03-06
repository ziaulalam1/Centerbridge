import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.database import init_db_pool, close_db_pool
from app.health import router as health_router
from app.ingestion import router as ingestion_router
from app.replay import router as replay_router
from app.worker import delivery_worker

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db_pool()
    worker_task = asyncio.create_task(delivery_worker())
    yield
    worker_task.cancel()
    try:
        await worker_task
    except asyncio.CancelledError:
        pass
    await close_db_pool()


app = FastAPI(title="Webhook Relay & Event Inbox", lifespan=lifespan)

app.include_router(health_router)
app.include_router(ingestion_router)
app.include_router(replay_router)
