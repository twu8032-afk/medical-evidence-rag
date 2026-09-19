from uuid import UUID

from pydantic import BaseModel, Field

from app.db.models import IndexStatus


class VectorIndexBuildRequest(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    document_version_ids: list[UUID] | None = Field(default=None, max_length=100)


class VectorIndexBuildResponse(BaseModel):
    index_version_id: UUID
    label: str
    status: IndexStatus
    document_count: int
    chunk_count: int
    embedded_chunk_count: int
    total_latency_ms: int
    total_prompt_tokens: int
    request_id: str
