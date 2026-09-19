"""Build and publish immutable embedding snapshots for published evidence."""

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.db.models import Chunk, DocumentVersion, DocumentVersionStatus, IndexDocumentVersion, IndexStatus, IndexVersion
from app.indexing.embedding import EmbeddingProvider, EmbeddingProviderError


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


async def build_vector_index(
    engine: AsyncEngine,
    command: IndexBuildCommand,
    provider: EmbeddingProvider,
    batch_size: int,
    request_id: str,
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
        versions = await _select_document_versions(session, command.document_version_ids)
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
        index_version = IndexVersion(
            label=command.label,
            status=IndexStatus.BUILDING,
            chunking_config={"strategy": "markdown-paragraph", "respect_structure": True},
            embedding_config={
                "provider": provider.provider_name,
                "model": provider.model_name,
                "dimensions": provider.dimensions,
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
