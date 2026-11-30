"""Database-backed retrieval for published, traceable evidence."""

from dataclasses import dataclass
from datetime import date, datetime, timezone
from time import perf_counter
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.core.config import get_settings
from app.db.models import (
    AnswerStatus,
    Chunk,
    DocumentType,
    DocumentVersion,
    DocumentVersionStatus,
    IngestionJob,
    IngestionStatus,
    IndexStatus,
    IndexVersion,
    QueryAudit,
    RetrievalStrategy,
    Section,
    SourceDocument,
)
from app.indexing.embedding import EmbeddingProvider, EmbeddingProviderError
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
    index_version_id: UUID | None = None


class EvidenceSearchError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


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
        "index_version_id": str(filters.index_version_id) if filters.index_version_id else None,
    }


def _candidate_statement(filters: EvidenceFilters):
    successful_ingestion_rows = (
        select(
            IngestionJob.document_version_id.label("document_version_id"),
            IngestionJob.index_version_id.label("index_version_id"),
            func.row_number()
            .over(
                partition_by=IngestionJob.document_version_id,
                order_by=(IngestionJob.finished_at.desc().nullslast(), IngestionJob.id.desc()),
            )
            .label("rank"),
        )
        .where(IngestionJob.status == IngestionStatus.SUCCEEDED)
        .subquery()
    )
    latest_successful_ingestions = (
        select(
            successful_ingestion_rows.c.document_version_id,
            successful_ingestion_rows.c.index_version_id,
        )
        .where(successful_ingestion_rows.c.rank == 1)
        .subquery()
    )
    statement = (
        select(Chunk, Section, DocumentVersion, SourceDocument, latest_successful_ingestions.c.index_version_id)
        .join(Section, Chunk.section_id == Section.id)
        .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
        .join(SourceDocument, DocumentVersion.source_document_id == SourceDocument.id)
        .outerjoin(
            latest_successful_ingestions,
            latest_successful_ingestions.c.document_version_id == DocumentVersion.id,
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


async def _select_vector_index(session, filters: EvidenceFilters, provider: EmbeddingProvider) -> IndexVersion:
    statement = select(IndexVersion).where(
        IndexVersion.status == IndexStatus.PUBLISHED,
        IndexVersion.embedded_chunk_count == IndexVersion.chunk_count,
        IndexVersion.chunk_count > 0,
    )
    if filters.index_version_id is not None:
        statement = statement.where(IndexVersion.id == filters.index_version_id)
    else:
        statement = statement.order_by(IndexVersion.published_at.desc(), IndexVersion.created_at.desc()).limit(1)
    index_version = (await session.scalars(statement)).first()
    if index_version is None:
        raise EvidenceSearchError("vector_index_not_available", "No complete published vector index is available for this search.")

    config = index_version.embedding_config
    if (
        config.get("provider") != provider.provider_name
        or config.get("model") != provider.model_name
        or config.get("dimensions") != provider.dimensions
    ):
        raise EvidenceSearchError(
            "embedding_model_mismatch",
            "The configured embedding provider does not match the selected vector index.",
        )
    return index_version


async def _vector_rows(
    session,
    query_vector: tuple[float, ...],
    filters: EvidenceFilters,
    index_version_id: UUID,
    min_similarity: float,
    include_diagnostics: bool = False,
):
    base_statement = """
        SELECT
          chunk.id,
          chunk.citation_id,
          chunk.text,
          chunk.page_start,
          chunk.page_end,
          section.section_path,
          document_version.version_label,
          document_version.effective_date,
          source_document.title,
          source_document.organization,
          source_document.document_type,
          source_document.source_url,
          1 - (embedding.embedding <=> CAST(:query_vector AS vector)) AS score
        FROM chunk_embeddings AS embedding
        JOIN index_versions AS index_version ON index_version.id = embedding.index_version_id
        JOIN index_document_versions AS snapshot
          ON snapshot.index_version_id = embedding.index_version_id
        JOIN chunks AS chunk
          ON chunk.id = embedding.chunk_id
          AND chunk.document_version_id = snapshot.document_version_id
        JOIN sections AS section ON section.id = chunk.section_id
        JOIN document_versions AS document_version ON document_version.id = chunk.document_version_id
        JOIN source_documents AS source_document ON source_document.id = document_version.source_document_id
        WHERE embedding.index_version_id = CAST(:index_version_id AS uuid)
          AND index_version.status = 'published'
          AND document_version.status = 'published'
    """
    parameters: dict[str, object] = {
        "query_vector": "[" + ",".join(format(value, ".10g") for value in query_vector) + "]",
        "index_version_id": str(index_version_id),
        "limit": filters.limit,
        "min_similarity": min_similarity,
    }
    if filters.document_type is not None:
        base_statement += " AND source_document.document_type = :document_type"
        parameters["document_type"] = filters.document_type.value
    if filters.organization is not None:
        base_statement += " AND source_document.organization = :organization"
        parameters["organization"] = filters.organization
    if filters.version is not None:
        base_statement += " AND document_version.version_label = :version"
        parameters["version"] = filters.version
    if filters.effective_date is not None:
        base_statement += " AND document_version.effective_date = :effective_date"
        parameters["effective_date"] = filters.effective_date
    filtered_statement = (
        "SELECT COUNT(*) OVER() AS total_candidates, * FROM ("
        + base_statement
        + ") AS candidates WHERE score >= :min_similarity "
        "ORDER BY score DESC, citation_id LIMIT :limit"
    )
    rows = (await session.execute(text(filtered_statement), parameters)).mappings().all()
    if not include_diagnostics:
        return rows, None

    stats_statement = (
        "SELECT COUNT(*) AS candidate_count_before_threshold, "
        "COUNT(*) FILTER (WHERE score >= :min_similarity) AS candidate_count_after_threshold, "
        "MAX(score) AS max_similarity FROM ("
        + base_statement
        + ") AS candidates"
    )
    stats = (await session.execute(text(stats_statement), parameters)).mappings().one()
    return rows, {
        "candidate_count_before_threshold": int(stats["candidate_count_before_threshold"]),
        "candidate_count_after_threshold": int(stats["candidate_count_after_threshold"]),
        "max_similarity": float(stats["max_similarity"]) if stats["max_similarity"] is not None else None,
        "returned_citations": [
            {"citation_id": row["citation_id"], "rank": rank, "score": float(row["score"])}
            for rank, row in enumerate(rows, start=1)
        ],
    }


async def search_evidence(
    engine: AsyncEngine,
    query: str,
    filters: EvidenceFilters,
    request_id: str,
    strategy: RetrievalStrategy = RetrievalStrategy.KEYWORD,
    embedding_provider: EmbeddingProvider | None = None,
    record_audit: bool = True,
    vector_min_similarity: float | None = None,
    include_diagnostics: bool = False,
) -> EvidenceSearchResponse:
    """Retrieve ranked evidence, optionally recording its own audit entry."""
    started_at = perf_counter()
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        filter_config = _filter_config(filters)
        if strategy == RetrievalStrategy.VECTOR:
            min_similarity = (
                get_settings().vector_min_similarity if vector_min_similarity is None else vector_min_similarity
            )
            if embedding_provider is None:
                raise EvidenceSearchError("embedding_not_configured", "Embedding API credentials are not configured.")
            index_version = await _select_vector_index(session, filters, embedding_provider)
            try:
                embedding = (await embedding_provider.embed([query]))[0]
            except EmbeddingProviderError as error:
                failure_retrieval_config = {
                    "strategy": "vector-exact-cosine-v1",
                    "filters": filter_config,
                    "limit": filters.limit,
                    "index_version_ids": [str(index_version.id)],
                    "embedding": index_version.embedding_config,
                    "min_similarity": min_similarity,
                    "failure": {
                        "service_unavailable": True,
                        "code": error.code,
                        "detail": error.detail,
                    },
                    "degradation": {
                        "applied": False,
                        "reason": "Keyword fallback is not configured for vector retrieval.",
                    },
                }
                session.add(
                    QueryAudit(
                        request_id=request_id,
                        query=query,
                        answer_status=AnswerStatus.INSUFFICIENT_EVIDENCE,
                        index_version_id=index_version.id,
                        retrieval_config=failure_retrieval_config,
                        model_config=index_version.embedding_config,
                        latency_ms=int((perf_counter() - started_at) * 1000),
                        cost_microunits=0,
                    )
                )
                await session.commit()
                raise EvidenceSearchError(error.code, error.detail) from error
            rows, diagnostics = await _vector_rows(
                session,
                embedding.vector,
                filters,
                index_version.id,
                min_similarity,
                include_diagnostics,
            )
            selected = list(rows)
            total_candidates = int(rows[0]["total_candidates"]) if rows else 0
            index_version_ids = [index_version.id]
            retrieval_config = {
                "strategy": "vector-exact-cosine-v1",
                "filters": filter_config,
                "limit": filters.limit,
                "index_version_ids": [str(index_version.id)],
                "embedding": index_version.embedding_config,
                "query_embedding_latency_ms": embedding.latency_ms,
                "min_similarity": min_similarity,
                "threshold_strategy": "absolute-cosine-v1",
            }
            if diagnostics is not None:
                retrieval_config["diagnostics"] = diagnostics
            model_config = index_version.embedding_config
        else:
            rows = (await session.execute(_candidate_statement(filters))).all()
            candidates = [CandidateEvidence(*row) for row in rows]
            candidates_by_citation = {candidate.chunk.citation_id: candidate for candidate in candidates}
            retrieved = KeywordRetriever().search(query, (candidate.retrieval_chunk() for candidate in candidates))
            selected = retrieved[: filters.limit]
            total_candidates = len(rows)
            index_version_ids = list(
                dict.fromkeys(
                    candidate.index_version_id for candidate in candidates if candidate.index_version_id is not None
                )
            )
            retrieval_config = {
                "strategy": "keyword-structured-field-pruning-v2",
                "filters": filter_config,
                "limit": filters.limit,
                "index_version_ids": [str(index_version_id) for index_version_id in index_version_ids],
            }
            model_config = {"provider": "none", "strategy": "keyword-baseline"}
        latency_ms = int((perf_counter() - started_at) * 1000)
        if record_audit:
            session.add(
                QueryAudit(
                    request_id=request_id,
                    query=query,
                    answer_status=AnswerStatus.ANSWERED if selected else AnswerStatus.INSUFFICIENT_EVIDENCE,
                    index_version_id=index_version_ids[0] if len(index_version_ids) == 1 else None,
                    retrieval_config=retrieval_config,
                    model_config=model_config,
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
        strategy=strategy,
        total_candidates=total_candidates,
        results=[
            EvidenceSearchResult(
                citation_id=result["citation_id"] if strategy == RetrievalStrategy.VECTOR else result.chunk.chunk_id,
                score=float(result["score"]) if strategy == RetrievalStrategy.VECTOR else result.score,
                matched_terms=[] if strategy == RetrievalStrategy.VECTOR else list(result.matched_terms),
                document_title=result["title"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].source_document.title,
                organization=result["organization"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].source_document.organization,
                document_type=result["document_type"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].source_document.document_type,
                version=result["version_label"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].document_version.version_label,
                effective_date=result["effective_date"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].document_version.effective_date,
                section_path=result["section_path"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].section.section_path,
                page_start=result["page_start"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].chunk.page_start,
                page_end=result["page_end"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].chunk.page_end,
                excerpt=result["text"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].chunk.text,
                source_url=result["source_url"] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].source_document.source_url,
                index_version_id=index_version_ids[0] if strategy == RetrievalStrategy.VECTOR else candidates_by_citation[result.chunk.chunk_id].index_version_id,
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
