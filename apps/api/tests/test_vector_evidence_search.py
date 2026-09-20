from dataclasses import dataclass

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.db.models import DocumentType, QueryAudit, RetrievalStrategy
from app.indexing.embedding import EmbeddingResult
from app.indexing.service import IndexBuildCommand, build_vector_index
from app.retrieval.service import EvidenceFilters, EvidenceSearchError, search_evidence
from test_vector_index_service import import_fixture


@dataclass
class SearchEmbeddingProvider:
    dimensions: int = 4096
    provider_name: str = "fake"
    model_name: str = "fake-embedding-v1"

    async def embed(self, inputs: list[str]) -> list[EmbeddingResult]:
        return [EmbeddingResult((1.0,) + (0.0,) * 4095, 7, 5, "search-request") for _ in inputs]


@pytest.mark.asyncio
async def test_vector_search_uses_complete_published_snapshot_and_audits(database_engine: AsyncEngine):
    imported = await import_fixture(database_engine)
    provider = SearchEmbeddingProvider()
    index = await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-search-2024-03", (imported.document_version_id,)),
        provider,
        2,
        "vector-search-build",
    )

    response = await search_evidence(
        database_engine,
        "禁忌症核对",
        EvidenceFilters(document_type=DocumentType.DRUG_LABEL, limit=1),
        "vector-search-request",
        RetrievalStrategy.VECTOR,
        provider,
    )

    assert response.strategy == RetrievalStrategy.VECTOR
    assert response.index_version_ids == [index.index_version_id]
    assert response.total_candidates == 2
    assert len(response.results) == 1
    assert response.results[0].citation_id.startswith("CIT-")
    assert response.results[0].matched_terms == []
    assert response.retrieval_config["strategy"] == "vector-exact-cosine-v1"
    assert response.retrieval_config["embedding"] == {
        "provider": "fake",
        "model": "fake-embedding-v1",
        "dimensions": 4096,
    }

    session_factory = async_sessionmaker(database_engine)
    async with session_factory() as session:
        audit = await session.scalar(select(QueryAudit).where(QueryAudit.request_id == "vector-search-request"))
    assert audit is not None
    assert audit.index_version_id == index.index_version_id
    assert audit.model_config == response.retrieval_config["embedding"]


@pytest.mark.asyncio
async def test_vector_search_applies_metadata_filters(database_engine: AsyncEngine):
    imported = await import_fixture(database_engine)
    provider = SearchEmbeddingProvider()
    await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-filter-2024-03", (imported.document_version_id,)),
        provider,
        2,
        "vector-filter-build",
    )

    response = await search_evidence(
        database_engine,
        "禁忌症核对",
        EvidenceFilters(organization="不存在的机构"),
        "vector-filter-request",
        RetrievalStrategy.VECTOR,
        provider,
    )

    assert response.results == []
    assert response.total_candidates == 0


@pytest.mark.asyncio
async def test_vector_search_rejects_missing_or_incompatible_snapshot(database_engine: AsyncEngine):
    provider = SearchEmbeddingProvider()
    with pytest.raises(EvidenceSearchError, match="No complete published vector index") as unavailable:
        await search_evidence(
            database_engine,
            "禁忌症核对",
            EvidenceFilters(),
            "vector-missing-index",
            RetrievalStrategy.VECTOR,
            provider,
        )
    assert unavailable.value.code == "vector_index_not_available"

    imported = await import_fixture(database_engine)
    await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-mismatch-2024-03", (imported.document_version_id,)),
        provider,
        2,
        "vector-mismatch-build",
    )
    incompatible_provider = SearchEmbeddingProvider(model_name="different-model")
    with pytest.raises(EvidenceSearchError, match="does not match") as mismatch:
        await search_evidence(
            database_engine,
            "禁忌症核对",
            EvidenceFilters(),
            "vector-model-mismatch",
            RetrievalStrategy.VECTOR,
            incompatible_provider,
        )
    assert mismatch.value.code == "embedding_model_mismatch"
