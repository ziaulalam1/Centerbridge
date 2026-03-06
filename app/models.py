from pydantic import BaseModel
from typing import Any


class InboundWebhook(BaseModel):
    payload: dict[str, Any]
