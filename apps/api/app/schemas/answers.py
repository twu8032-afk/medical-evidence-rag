from datetime import date
from uuid import UUID

from pydantic import BaseModel, Field

from app.db.models import AnswerStatus, DocumentType, RetrievalStrategy
from app.schemas.evidence import EvidenceSearchResult


class EvidenceAnswerRequest(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    document_type: DocumentType | None = None
    organization: str | None = Field(default=None, min_length=1, max_length=300)
    version: str | None = Field(default=None, min_length=1, max_length=100)
    effective_date: date | None = None
    limit: int = Field(default=10, ge=1, le=20)
    strategy: RetrievalStrategy = RetrievalStrategy.KEYWORD
    index_version_id: UUID | None = None


class AnswerClaim(BaseModel):
    text: str
    citation_ids: list[str]


class EvidenceAnswerResponse(BaseModel):
    request_id: str
    query: str
    status: AnswerStatus
    detail: str
    answer: str | None
    claims: list[AnswerClaim]
    retrieval_config: dict[str, object]
    index_version_ids: list[UUID]
    strategy: RetrievalStrategy
    results: list[EvidenceSearchResult]
