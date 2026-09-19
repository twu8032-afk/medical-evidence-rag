from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.db.models import DocumentType, DocumentVersionStatus, IngestionStatus


class DocumentImportRequest(BaseModel):
    source_file_path: str = Field(min_length=1, max_length=1000)
    title: str = Field(min_length=1, max_length=500)
    organization: str = Field(min_length=1, max_length=300)
    document_type: DocumentType
    source_url: str = Field(min_length=1, max_length=2000)
    license_notice: str = Field(min_length=1)
    version_label: str = Field(min_length=1, max_length=100)
    effective_date: date
    publication_date: date | None = None
    language: str = Field(default="zh-CN", min_length=1, max_length=20)


class IngestionResponse(BaseModel):
    ingestion_id: UUID
    status: IngestionStatus
    document_version_id: UUID | None
    document_version_status: DocumentVersionStatus | None
    index_version_id: UUID | None
    chunk_count: int | None
    error_code: str | None
    error_detail: str | None
    started_at: datetime | None
    finished_at: datetime | None
    request_id: str
