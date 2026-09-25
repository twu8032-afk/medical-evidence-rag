from dataclasses import dataclass

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.answering.service import answer_evidence
from app.db.models import DocumentType, QueryAudit, RetrievalStrategy
from app.indexing.embedding import EmbeddingProviderError, EmbeddingResult
from app.indexing.service import IndexBuildCommand, build_vector_index
from app.retrieval.service import EvidenceFilters, EvidenceSearchError, search_evidence
from test_vector_index_service import import_fixture


@dataclass
class SearchEmbeddingProvider:
    dimensions: int = 4096
    provider_name: str = "fake"
    model_name: str = "fake-embedding-v1"
    vector: tuple[float, ...] = (1.0,) + (0.0,) * 4095
    fail: bool = False

    async def embed(self, inputs: list[str]) -> list[EmbeddingResult]:
        if self.fail:
            raise EmbeddingProviderError("embedding_provider_unavailable", "Test provider is unavailable.")
        return [EmbeddingResult(self.vector, 7, 5, "search-request") for _ in inputs]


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
    assert response.retrieval_config["min_similarity"] == 0.75
    assert response.retrieval_config["threshold_strategy"] == "absolute-cosine-v1"


@pytest.mark.asyncio
async def test_vector_search_can_record_threshold_diagnostics_without_changing_results(database_engine: AsyncEngine):
    imported = await import_fixture(database_engine)
    provider = SearchEmbeddingProvider()
    await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-diagnostics-2024-03", (imported.document_version_id,)),
        provider,
        2,
        "vector-diagnostics-build",
    )

    response = await search_evidence(
        database_engine,
        "禁忌症核对",
        EvidenceFilters(document_type=DocumentType.DRUG_LABEL, limit=1),
        "vector-diagnostics-request",
        RetrievalStrategy.VECTOR,
        provider,
        include_diagnostics=True,
    )

    diagnostics = response.retrieval_config["diagnostics"]
    assert response.total_candidates == 2
    assert diagnostics["candidate_count_before_threshold"] == 2
    assert diagnostics["candidate_count_after_threshold"] == 2
    assert diagnostics["max_similarity"] == 1.0
    assert diagnostics["returned_citations"][0]["rank"] == 1


@pytest.mark.asyncio
async def test_vector_search_filters_results_below_similarity_threshold(database_engine: AsyncEngine):
    imported = await import_fixture(database_engine)
    index_provider = SearchEmbeddingProvider()
    await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-threshold-2024-03", (imported.document_version_id,)),
        index_provider,
        2,
        "vector-threshold-build",
    )

    response = await search_evidence(
        database_engine,
        "无关问题",
        EvidenceFilters(document_type=DocumentType.DRUG_LABEL, limit=10),
        "vector-threshold-request",
        RetrievalStrategy.VECTOR,
        SearchEmbeddingProvider(vector=(0.0, 1.0) + (0.0,) * 4094),
    )

    assert response.results == []
    assert response.total_candidates == 0
    assert response.retrieval_config["min_similarity"] == 0.75

    async with async_sessionmaker(database_engine)() as session:
        audit = await session.scalar(select(QueryAudit).where(QueryAudit.request_id == "vector-threshold-request"))
    assert audit is not None
    assert audit.answer_status.value == "insufficient_evidence"


@pytest.mark.asyncio
async def test_answer_refuses_when_vector_results_do_not_clear_threshold(database_engine: AsyncEngine):
    imported = await import_fixture(database_engine)
    await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-answer-threshold-2024-03", (imported.document_version_id,)),
        SearchEmbeddingProvider(),
        2,
        "vector-answer-threshold-build",
    )

    response = await answer_evidence(
        database_engine,
        "无关问题",
        EvidenceFilters(document_type=DocumentType.DRUG_LABEL),
        "vector-answer-threshold-request",
        RetrievalStrategy.VECTOR,
        SearchEmbeddingProvider(vector=(0.0, 1.0) + (0.0,) * 4094),
    )

    assert response.status.value == "insufficient_evidence"
    assert response.answer is None
    assert response.claims == []
    assert response.detail.startswith("当前已收录资料未提供足以回答")


@pytest.mark.asyncio
async def test_vector_provider_failure_is_audited_without_keyword_fallback(database_engine: AsyncEngine):
    imported = await import_fixture(database_engine)
    working_provider = SearchEmbeddingProvider()
    index = await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-failure-audit-2024-03", (imported.document_version_id,)),
        working_provider,
        2,
        "vector-failure-audit-build",
    )

    with pytest.raises(EvidenceSearchError) as failure:
        await search_evidence(
            database_engine,
            "禁忌症核对",
            EvidenceFilters(document_type=DocumentType.DRUG_LABEL),
            "vector-provider-failure",
            RetrievalStrategy.VECTOR,
            SearchEmbeddingProvider(fail=True),
        )

    assert failure.value.code == "embedding_provider_unavailable"
    async with async_sessionmaker(database_engine)() as session:
        audit = await session.scalar(select(QueryAudit).where(QueryAudit.request_id == "vector-provider-failure"))
    assert audit is not None
    assert audit.index_version_id == index.index_version_id
    assert audit.answer_status.value == "insufficient_evidence"
    assert audit.retrieval_config["failure"] == {
        "service_unavailable": True,
        "code": "embedding_provider_unavailable",
        "detail": "Test provider is unavailable.",
    }
    assert audit.retrieval_config["degradation"] == {
        "applied": False,
        "reason": "Keyword fallback is not configured for vector retrieval.",
    }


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
