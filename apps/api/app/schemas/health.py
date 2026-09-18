from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    service: Literal["api"]
    request_id: str
    database: Literal["connected", "unavailable"]
