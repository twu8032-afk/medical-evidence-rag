"""Database-backed retrieval for published, traceable evidence."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from time import perf_counter
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.db.models import (
    AnswerStatus,
    Chunk,
    DocumentType,
    DocumentVersion,
    DocumentVersionStatus,
    IngestionJob,
    IngestionStatus,
    QueryAudit,
    Section,
    SourceDocument,
)
from app.ingestion.markdown import EvidenceChunk
from app.retrieval.keyword import KeywordRetriever
from app.schemas.evidence import CitationResponse, EvidenceSearchResponse, EvidenceSearchResult


@dataclass(frozen=True)
class EvidenceFilters:
    document_type: DocumentType | None = None
    organization: str | None = None
    version: str | None = None
    effective_date: date | None = None
    limit: int = 10


@dataclass(frozen=True)
class CandidateEvidence:
    chunk: Chunk
    section: Section
    document_version: DocumentVersion
    source_document: SourceDocument
    index_version_id: UUID | None

    def retrieval_chunk(self) -> EvidenceChunk:
        return EvidenceChunk(
            chunk_id=self.chunk.citation_id,
            text=self.chunk.text,
            document_id=str(self.source_document.id),
            document_title=self.source_document.title,
            document_version=self.document_version.version_label,
            effective_date=self.document_version.effective_date,
            source_url=self.source_document.source_url,
            page_number=self.chunk.page_start or self.section.page_start or 0,
            section_path=tuple(self.section.section_path),
        )


def _filter_config(filters: EvidenceFilters) -> dict[str, object]:
    return {
        "document_type": filters.document_type.value if filters.document_type else None,
        "organization": filters.organization,
        "version": filters.version,
        "effective_date": filters.effective_date.isoformat() if filters.effective_date else None,
    }


def _candidate_statement(filters: EvidenceFilters):
    statement = (
        select(Chunk, Section, DocumentVersion, SourceDocument, IngestionJob.index_version_id)
        .join(Section, Chunk.section_id == Section.id)
        .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
        .join(SourceDocument, DocumentVersion.source_document_id == SourceDocument.id)
        .outerjoin(
            IngestionJob,
            and_(
                IngestionJob.document_version_id == DocumentVersion.id,
                IngestionJob.status == IngestionStatus.SUCCEEDED,
            ),
        )
        .where(DocumentVersion.status == DocumentVersionStatus.PUBLISHED)
        .order_by(DocumentVersion.effective_date.desc(), Chunk.ordinal)
    )
    if filters.document_type is not None:
        statement = statement.where(SourceDocument.document_type == filters.document_type)
    if filters.organization is not None:
        statement = statement.where(SourceDocument.organization == filters.organization)
    if filters.version is not None:
        statement = statement.where(DocumentVersion.version_label == filters.version)
    if filters.effective_date is not None:
        statement = statement.where(DocumentVersion.effective_date == filters.effective_date)
    return statement


async def search_evidence(
    engine: AsyncEngine,
    query: str,
    filters: EvidenceFilters,
    request_id: str,
) -> EvidenceSearchResponse:
    """Retrieve ranked evidence and persist an audit record for every request."""
    started_at = perf_counter()
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        rows = (await session.execute(_candidate_statement(filters))).all()

        candidates = [CandidateEvidence(*row) for row in rows]
        candidates_by_citation = {candidate.chunk.citation_id: candidate for candidate in candidates}
        retrieved = KeywordRetriever().search(query, (candidate.retrieval_chunk() for candidate in candidates))
        selected = retrieved[: filters.limit]
        index_version_ids = list(
            dict.fromkeys(
                candidate.index_version_id for candidate in candidates if candidate.index_version_id is not None
            )
        )
        filter_config = _filter_config(filters)
        retrieval_config = {
            "strategy": "keyword-baseline-v1",
            "filters": filter_config,
            "limit": filters.limit,
            "index_version_ids": [str(index_version_id) for index_version_id in index_version_ids],
        }
        latency_ms = int((perf_counter() - started_at) * 1000)
        session.add(
            QueryAudit(
                request_id=request_id,
                query=query,
                answer_status=AnswerStatus.ANSWERED if selected else AnswerStatus.INSUFFICIENT_EVIDENCE,
                index_version_id=index_version_ids[0] if len(index_version_ids) == 1 else None,
                retrieval_config=retrieval_config,
                model_config={"provider": "none", "strategy": "keyword-baseline"},
                latency_ms=latency_ms,
                cost_microunits=0,
            )
        )
        await session.commit()

    return EvidenceSearchResponse(
        request_id=request_id,
        query=query,
        retrieval_config=retrieval_config,
        index_version_ids=index_version_ids,
        total_candidates=len(candidates),
        results=[
            EvidenceSearchResult(
                citation_id=result.chunk.chunk_id,
                score=result.score,
                matched_terms=list(result.matched_terms),
                document_title=candidates_by_citation[result.chunk.chunk_id].source_document.title,
                organization=candidates_by_citation[result.chunk.chunk_id].source_document.organization,
                document_type=candidates_by_citation[result.chunk.chunk_id].source_document.document_type,
                version=candidates_by_citation[result.chunk.chunk_id].document_version.version_label,
                effective_date=candidates_by_citation[result.chunk.chunk_id].document_version.effective_date,
                section_path=candidates_by_citation[result.chunk.chunk_id].section.section_path,
                page_start=candidates_by_citation[result.chunk.chunk_id].chunk.page_start,
                page_end=candidates_by_citation[result.chunk.chunk_id].chunk.page_end,
                excerpt=candidates_by_citation[result.chunk.chunk_id].chunk.text,
                source_url=candidates_by_citation[result.chunk.chunk_id].source_document.source_url,
                index_version_id=candidates_by_citation[result.chunk.chunk_id].index_version_id,
            )
            for result in selected
        ],
    )


async def get_citation(engine: AsyncEngine, citation_id: str) -> CitationResponse | None:
    """Return source context only when its document version remains published."""
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        row = (
            await session.execute(
                select(Chunk, Section, DocumentVersion, SourceDocument)
                .join(Section, Chunk.section_id == Section.id)
                .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
                .join(SourceDocument, DocumentVersion.source_document_id == SourceDocument.id)
                .where(
                    Chunk.citation_id == citation_id,
                    DocumentVersion.status == DocumentVersionStatus.PUBLISHED,
                )
            )
        ).one_or_none()
    if row is None:
        return None

    chunk, section, document_version, source_document = row
    return CitationResponse(
        citation_id=chunk.citation_id,
        document_title=source_document.title,
        organization=source_document.organization,
        document_type=source_document.document_type,
        version=document_version.version_label,
        effective_date=document_version.effective_date,
        section_path=section.section_path,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        text=chunk.text,
        section_text=section.text,
        source_url=source_document.source_url,
        license_notice=source_document.license_notice,
        retrieved_at=datetime.now(timezone.utc),
    )
