from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel

from app.db.models import DocumentType, RetrievalStrategy


class EvidenceSearchResult(BaseModel):
    citation_id: str
    score: float
    matched_terms: list[str]
    document_title: str
    organization: str
    document_type: DocumentType
    version: str
    effective_date: date
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    excerpt: str
    source_url: str
    index_version_id: UUID | None


class EvidenceSearchResponse(BaseModel):
    request_id: str
    query: str
    retrieval_config: dict[str, object]
    index_version_ids: list[UUID]
    strategy: RetrievalStrategy
    total_candidates: int
    results: list[EvidenceSearchResult]


class CitationResponse(BaseModel):
    citation_id: str
    document_title: str
    organization: str
    document_type: DocumentType
    version: str
    effective_date: date
    section_path: list[str]
    page_start: int | None
    page_end: int | None
    text: str
    section_text: str
    source_url: str
    license_notice: str
    retrieved_at: datetime
