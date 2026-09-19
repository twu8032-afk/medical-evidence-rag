from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Chunk, DocumentVersion, IngestionJob
from app.ingestion.service import DocumentImportCommand, DocumentImportError, import_markdown_document
from app.schemas.documents import DocumentImportRequest, IngestionResponse


router = APIRouter(tags=["documents"])
FIXTURES_ROOT = Path(__file__).resolve().parents[2] / "fixtures"


def _fixture_file(relative_path: str) -> Path:
    candidate = (FIXTURES_ROOT / relative_path).resolve()
    if candidate.suffix.lower() != ".md" or not candidate.is_relative_to(FIXTURES_ROOT):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Only fixture Markdown files are supported.")
    if not candidate.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Fixture Markdown file was not found.")
    return candidate


def _response(
    job: IngestionJob,
    request_id: str,
    document_version: DocumentVersion | None = None,
    chunk_count: int | None = None,
) -> IngestionResponse:
    return IngestionResponse(
        ingestion_id=job.id,
        status=job.status,
        document_version_id=job.document_version_id,
        document_version_status=document_version.status if document_version else None,
        index_version_id=job.index_version_id,
        chunk_count=chunk_count,
        error_code=job.error_code,
        error_detail=job.error_detail,
        started_at=job.started_at,
        finished_at=job.finished_at,
        request_id=request_id,
    )


@router.post("/documents", response_model=IngestionResponse, status_code=status.HTTP_201_CREATED)
async def create_document_import(payload: DocumentImportRequest, request: Request) -> IngestionResponse:
    source_file = _fixture_file(payload.source_file_path)
    command = DocumentImportCommand(
        source_file_uri=source_file.relative_to(FIXTURES_ROOT).as_posix(),
        source_bytes=source_file.read_bytes(),
        title=payload.title,
        organization=payload.organization,
        document_type=payload.document_type,
        source_url=payload.source_url,
        license_notice=payload.license_notice,
        version_label=payload.version_label,
        effective_date=payload.effective_date,
        publication_date=payload.publication_date,
        language=payload.language,
    )
    try:
        result = await import_markdown_document(request.app.state.database.engine, command)
    except DocumentImportError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT if error.code == "duplicate_file" else status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": error.code, "message": error.detail, "ingestion_id": str(error.ingestion_id)},
        ) from error

    return IngestionResponse(
        **result.__dict__,
        request_id=request.state.request_id,
    )


@router.get("/ingestions/{ingestion_id}", response_model=IngestionResponse)
async def get_ingestion(ingestion_id: UUID, request: Request) -> IngestionResponse:
    session_factory = async_sessionmaker(request.app.state.database.engine, expire_on_commit=False)
    async with session_factory() as session:
        job = await session.get(IngestionJob, ingestion_id)
        document_version = (
            await session.get(DocumentVersion, job.document_version_id)
            if job is not None and job.document_version_id is not None
            else None
        )
        chunk_count = (
            await session.scalar(select(func.count()).select_from(Chunk).where(Chunk.document_version_id == job.document_version_id))
            if job is not None and job.document_version_id is not None
            else None
        )
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ingestion task was not found.")
    return _response(job, request.state.request_id, document_version, chunk_count)
