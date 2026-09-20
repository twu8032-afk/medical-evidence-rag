from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.db.models import DocumentVersionStatus, IngestionStatus


class ClinicalTrialImportRequest(BaseModel):
    nct_id: str = Field(pattern=r"^NCT\d{8}$")


class ClinicalTrialImportResponse(BaseModel):
    ingestion_id: UUID
    nct_id: str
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
