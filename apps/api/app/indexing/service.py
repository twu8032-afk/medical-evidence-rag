"""Build and publish immutable embedding snapshots for published evidence."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.db.models import (
    Chunk,
    DocumentVersion,
    DocumentVersionStatus,
    IndexDocumentVersion,
    IndexStatus,
    IndexVersion,
    IngestionJob,
    IngestionStatus,
)
from app.indexing.embedding import EmbeddingProvider, EmbeddingProviderError
from app.registry.openfda_pilot import OpenFdaEmbeddingAuthorization


class IndexBuildError(ValueError):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class IndexBuildCommand:
    label: str
    document_version_ids: tuple[UUID, ...] | None = None


@dataclass(frozen=True)
class IndexBuildResult:
    index_version_id: UUID
    label: str
    status: IndexStatus
    document_count: int
    chunk_count: int
    embedded_chunk_count: int
    total_latency_ms: int
    total_prompt_tokens: int
    request_id: str


def _embedding_literal(vector: tuple[float, ...]) -> str:
    return "[" + ",".join(format(value, ".10g") for value in vector) + "]"


async def _select_document_versions(session: AsyncSession, requested_ids: tuple[UUID, ...] | None) -> list[DocumentVersion]:
    statement = select(DocumentVersion).order_by(DocumentVersion.effective_date, DocumentVersion.id)
    if requested_ids is None:
        statement = statement.where(DocumentVersion.status == DocumentVersionStatus.PUBLISHED)
    else:
        statement = statement.where(DocumentVersion.id.in_(requested_ids))
    versions = list((await session.scalars(statement)).all())
    if not versions:
        raise IndexBuildError("no_published_documents", "No published document versions are available for indexing.")
    if requested_ids is not None and (len(versions) != len(set(requested_ids)) or any(
        version.status != DocumentVersionStatus.PUBLISHED for version in versions
    )):
        raise IndexBuildError("document_version_not_published", "Every requested document version must exist and be published.")
    return versions


async def _mark_failed(engine: AsyncEngine, index_id: UUID, error: EmbeddingProviderError) -> None:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory.begin() as session:
        index_version = await session.get(IndexVersion, index_id)
        if index_version is not None:
            index_version.status = IndexStatus.FAILED
            index_version.error_code = error.code
            index_version.error_detail = error.detail


async def _select_authorized_openfda_versions(
    session: AsyncSession,
    requested_ids: tuple[UUID, ...] | None,
    authorization: OpenFdaEmbeddingAuthorization,
) -> list[DocumentVersion]:
    if requested_ids is None:
        raise IndexBuildError("embedding_authorization_required", "Controlled embedding requires explicit document_version_ids.")
    if len(requested_ids) != len(set(requested_ids)):
        raise IndexBuildError("duplicate_document_versions", "Controlled embedding document_version_ids must be unique.")
    authorized_files = {record.source_file for record in authorization.records}
    versions = list(
        (
            await session.scalars(
                select(DocumentVersion)
                .where(DocumentVersion.id.in_(requested_ids), DocumentVersion.status == DocumentVersionStatus.PUBLISHED)
                .order_by(DocumentVersion.source_file_uri, DocumentVersion.id)
            )
        ).all()
    )
    if len(versions) != len(requested_ids) or len(versions) != len(authorization.records):
        raise IndexBuildError("embedding_scope_mismatch", "Requested documents must be exactly the five authorized OpenFDA records.")
    if any(version.source_file_uri not in authorized_files for version in versions):
        raise IndexBuildError("embedding_scope_mismatch", "A requested document is outside the authorized OpenFDA pilot.")
    if {version.source_file_uri for version in versions} != authorized_files:
        raise IndexBuildError("embedding_scope_mismatch", "The controlled embedding request must include every authorized OpenFDA record.")
    for version in versions:
        record = next(item for item in authorization.records if item.source_file == version.source_file_uri)
        ingestion = await session.scalar(
            select(IngestionJob)
            .where(IngestionJob.document_version_id == version.id, IngestionJob.status == IngestionStatus.SUCCEEDED)
            .order_by(IngestionJob.finished_at.desc())
        )
        manifest = ingestion.input_manifest if ingestion is not None else None
        if not isinstance(manifest, dict) or any(
            manifest.get(field) != expected
            for field, expected in (
                ("source_sha256", record.source_sha256),
                ("label_id", record.label_id),
                ("set_id", record.set_id),
            )
        ):
            raise IndexBuildError("embedding_provenance_mismatch", "A requested document does not match the authorized OpenFDA provenance.")
    return versions


async def build_vector_index(
    engine: AsyncEngine,
    command: IndexBuildCommand,
    provider: EmbeddingProvider,
    batch_size: int,
    request_id: str,
    authorization: OpenFdaEmbeddingAuthorization | None = None,
) -> IndexBuildResult:
    """Publish an index only after every snapshot chunk has a valid embedding."""
    if batch_size < 1:
        raise IndexBuildError("invalid_batch_size", "Embedding batch size must be at least one.")
    if provider.dimensions != 4096:
        raise IndexBuildError("embedding_dimension_unsupported", "This index snapshot requires 4096-dimensional embeddings.")

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory.begin() as session:
        existing_index = await session.scalar(select(IndexVersion.id).where(IndexVersion.label == command.label))
        if existing_index is not None:
            raise IndexBuildError("index_label_conflict", "An index version with this label already exists.")
        if authorization is None:
            versions = await _select_document_versions(session, command.document_version_ids)
        else:
            if provider.provider_name != authorization.provider or provider.model_name != authorization.model:
                raise IndexBuildError("embedding_authorization_provider_mismatch", "The provider is not the one authorized for this pilot.")
            if provider.dimensions != authorization.dimensions:
                raise IndexBuildError("embedding_authorization_dimension_mismatch", "The provider dimensions are not authorized for this pilot.")
            versions = await _select_authorized_openfda_versions(session, command.document_version_ids, authorization)
        chunks = list(
            (
                await session.scalars(
                    select(Chunk).where(Chunk.document_version_id.in_([version.id for version in versions])).order_by(
                        Chunk.document_version_id, Chunk.ordinal
                    )
                )
            ).all()
        )
        if not chunks:
            raise IndexBuildError("no_indexable_chunks", "The selected document versions have no evidence chunks.")
        if authorization is not None:
            if len(chunks) != authorization.max_embedding_chunks:
                raise IndexBuildError("embedding_chunk_limit_exceeded", "The selected OpenFDA pilot must contain exactly the authorized chunk count.")
            if len(chunks) > authorization.max_embedding_requests:
                raise IndexBuildError("embedding_request_limit_exceeded", "The selected OpenFDA pilot exceeds the authorized request limit.")
            existing_embeddings = await session.scalar(
                text("SELECT count(*) FROM chunk_embeddings WHERE chunk_id = ANY(CAST(:chunk_ids AS uuid[]))"),
                {"chunk_ids": [str(chunk.id) for chunk in chunks]},
            )
            if existing_embeddings:
                raise IndexBuildError("embedding_already_exists", "The controlled embedding pilot cannot rerun chunks with existing embeddings.")
            request_count = (len(chunks) + batch_size - 1) // batch_size
            if request_count > authorization.max_embedding_requests:
                raise IndexBuildError("embedding_request_limit_exceeded", "The selected OpenFDA pilot exceeds the authorized request limit.")
        index_version = IndexVersion(
            label=command.label,
            status=IndexStatus.BUILDING,
            chunking_config={"strategy": "markdown-paragraph", "respect_structure": True},
            embedding_config={
                "provider": provider.provider_name,
                "model": provider.model_name,
                "dimensions": provider.dimensions,
                **({
                    "authorization_manifest_sha256": authorization.manifest_sha256,
                    "authorized_chunk_limit": authorization.max_embedding_chunks,
                    "authorized_request_limit": authorization.max_embedding_requests,
                    "authorized_retry_limit": authorization.max_retry_per_request,
                    "cost_budget_usd": authorization.cost_budget_usd,
                    "cost_reporting": "provider_usage_only; provider did not return price metadata",
                } if authorization is not None else {}),
            },
            document_count=len(versions),
            chunk_count=len(chunks),
        )
        session.add(index_version)
        await session.flush()
        for version in versions:
            session.add(IndexDocumentVersion(index_version_id=index_version.id, document_version_id=version.id))
        index_id = index_version.id

    total_latency_ms = 0
    total_prompt_tokens = 0
    embedded_chunk_count = 0
    try:
        for batch_start in range(0, len(chunks), batch_size):
            batch = chunks[batch_start : batch_start + batch_size]
            embeddings = await provider.embed([chunk.text for chunk in batch])
            if len(embeddings) != len(batch):
                raise EmbeddingProviderError("embedding_provider_invalid_response", "Embedding provider returned an incomplete batch.")
            async with session_factory.begin() as session:
                for chunk, embedding in zip(batch, embeddings, strict=True):
                    await session.execute(
                        text(
                            """
                            INSERT INTO chunk_embeddings
                              (id, index_version_id, chunk_id, embedding, input_sha256, provider_request_id, latency_ms, prompt_tokens)
                            VALUES
                              (CAST(:id AS uuid), CAST(:index_version_id AS uuid), CAST(:chunk_id AS uuid), CAST(:embedding AS vector), :input_sha256, :provider_request_id, :latency_ms, :prompt_tokens)
                            """
                        ),
                        {
                            "id": str(uuid4()),
                            "index_version_id": str(index_id),
                            "chunk_id": str(chunk.id),
                            "embedding": _embedding_literal(embedding.vector),
                            "input_sha256": sha256(chunk.text.encode("utf-8")).hexdigest(),
                            "provider_request_id": embedding.provider_request_id,
                            "latency_ms": embedding.latency_ms,
                            "prompt_tokens": embedding.prompt_tokens,
                        },
                    )
                    total_latency_ms += embedding.latency_ms or 0
                    total_prompt_tokens += embedding.prompt_tokens or 0
                    embedded_chunk_count += 1
    except EmbeddingProviderError as error:
        await _mark_failed(engine, index_id, error)
        raise IndexBuildError(error.code, error.detail) from error

    async with session_factory.begin() as session:
        index_version = await session.get(IndexVersion, index_id)
        assert index_version is not None
        index_version.embedded_chunk_count = embedded_chunk_count
        index_version.total_latency_ms = total_latency_ms
        index_version.total_prompt_tokens = total_prompt_tokens
        index_version.cost_microunits = 0
        index_version.status = IndexStatus.PUBLISHED
        index_version.published_at = datetime.now(timezone.utc)

    return IndexBuildResult(
        index_version_id=index_id,
        label=command.label,
        status=IndexStatus.PUBLISHED,
        document_count=len(versions),
        chunk_count=len(chunks),
        embedded_chunk_count=embedded_chunk_count,
        total_latency_ms=total_latency_ms,
        total_prompt_tokens=total_prompt_tokens,
        request_id=request_id,
    )
