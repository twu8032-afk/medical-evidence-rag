from dataclasses import dataclass
from datetime import date
from pathlib import Path
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import DocumentType
from app.indexing.embedding import EmbeddingProviderError, EmbeddingResult
from app.indexing.service import IndexBuildCommand, IndexBuildError, build_vector_index
from app.ingestion.service import DocumentImportCommand, import_markdown_document
from app.registry.openfda_pilot import OpenFdaEmbeddingAuthorization


@dataclass
class FakeEmbeddingProvider:
    dimensions: int = 4096
    provider_name: str = "fake"
    model_name: str = "fake-embedding-v1"
    fail: bool = False

    async def embed(self, inputs: list[str]) -> list[EmbeddingResult]:
        if self.fail:
            raise EmbeddingProviderError("embedding_provider_unavailable", "Test provider is unavailable.")
        return [
            EmbeddingResult((float(index + 1),) + (0.0,) * 4095, 3 if index == 0 else None, 4 if index == 0 else None, "fake-request")
            for index, _ in enumerate(inputs)
        ]


async def import_fixture(engine: AsyncEngine):
    source = Path(__file__).resolve().parents[1] / "fixtures" / "alpanin" / "2024.03.md"
    return await import_markdown_document(
        engine,
        DocumentImportCommand(
            source_file_uri="alpanin/2024.03.md",
            source_bytes=source.read_bytes(),
            title="阿尔法宁片说明书（虚构演示资料）",
            organization="示例药品资料中心",
            document_type=DocumentType.DRUG_LABEL,
            source_url="https://example.invalid/documents/alpanin",
            license_notice="虚构演示资料，仅用于自动化测试和产品演示。",
            version_label="2024.03",
            effective_date=date(2024, 3, 1),
            publication_date=None,
            language="zh-CN",
        ),
    )


@pytest.mark.asyncio
async def test_build_publishes_frozen_snapshot_and_embeddings(database_engine: AsyncEngine):
    imported = await import_fixture(database_engine)
    result = await build_vector_index(
        database_engine,
        IndexBuildCommand("vector-2024-03", (imported.document_version_id,)),
        FakeEmbeddingProvider(),
        1,
        "vector-build-1",
    )

    assert result.status.value == "published"
    assert (result.document_count, result.chunk_count, result.embedded_chunk_count) == (1, 2, 2)
    assert result.total_prompt_tokens == 6

    async with database_engine.connect() as connection:
        index = (
            await connection.execute(
                text("SELECT status, document_count, chunk_count, embedded_chunk_count FROM index_versions WHERE id = CAST(:id AS uuid)"),
                {"id": str(result.index_version_id)},
            )
        ).one()
        snapshot_count = (
            await connection.execute(
                text("SELECT count(*) FROM index_document_versions WHERE index_version_id = CAST(:id AS uuid)"),
                {"id": str(result.index_version_id)},
            )
        ).scalar_one()
        embedding = (
            await connection.execute(
                text("SELECT vector_dims(embedding), input_sha256, prompt_tokens FROM chunk_embeddings WHERE index_version_id = CAST(:id AS uuid) LIMIT 1"),
                {"id": str(result.index_version_id)},
            )
        ).one()

    assert index == ("published", 1, 2, 2)
    assert snapshot_count == 1
    assert embedding[0] == 4096
    assert len(embedding[1]) == 64
    assert embedding[2] == 3


@pytest.mark.asyncio
async def test_failed_build_isolated_from_existing_indexes(database_engine: AsyncEngine):
    await import_fixture(database_engine)

    with pytest.raises(IndexBuildError, match="unavailable") as failure:
        await build_vector_index(
            database_engine,
            IndexBuildCommand("failed-vector-index"),
            FakeEmbeddingProvider(fail=True),
            2,
            "vector-build-failure",
        )

    assert failure.value.code == "embedding_provider_unavailable"
    async with database_engine.connect() as connection:
        failed = (
            await connection.execute(
                text("SELECT status, error_code FROM index_versions WHERE label = 'failed-vector-index'")
            )
        ).one()
        embedding_count = (
            await connection.execute(text("SELECT count(*) FROM chunk_embeddings"))
        ).scalar_one()
    assert failed == ("failed", "embedding_provider_unavailable")
    assert embedding_count == 0


@pytest.mark.asyncio
async def test_index_label_must_be_unique(database_engine: AsyncEngine):
    await import_fixture(database_engine)
    command = IndexBuildCommand("unique-vector-index")
    await build_vector_index(database_engine, command, FakeEmbeddingProvider(), 2, "vector-build-unique-1")

    with pytest.raises(IndexBuildError, match="already exists") as failure:
        await build_vector_index(database_engine, command, FakeEmbeddingProvider(), 2, "vector-build-unique-2")

    assert failure.value.code == "index_label_conflict"


@pytest.mark.asyncio
async def test_controlled_embedding_requires_explicit_document_scope(database_engine: AsyncEngine):
    authorization = OpenFdaEmbeddingAuthorization(
        manifest_sha256="a" * 64,
        records=(),
        provider="fake",
        api_base_url="https://embedding.example",
        model="fake-embedding-v1",
        dimensions=4096,
        max_embedding_chunks=264,
        max_embedding_requests=264,
        max_retry_per_request=2,
        cost_budget_usd=2.0,
        hard_stop_on_budget_exceeded=True,
    )

    with pytest.raises(IndexBuildError, match="explicit document_version_ids") as failure:
        await build_vector_index(
            database_engine,
            IndexBuildCommand("controlled-scope-required"),
            FakeEmbeddingProvider(),
            8,
            "controlled-scope-test",
            authorization,
        )

    assert failure.value.code == "embedding_authorization_required"
