from uuid import uuid4
import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine


def test_migration_revision_identifiers_fit_alembic_version_column():
    migrations_root = Path(__file__).resolve().parents[1] / "app" / "db" / "migrations" / "versions"
    for path in migrations_root.glob("*.py"):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        assert len(module.revision) <= 32


async def create_source_and_version(engine: AsyncEngine, *, file_hash: str = "a" * 64) -> tuple[str, str]:
    source_id = str(uuid4())
    version_id = str(uuid4())
    async with engine.begin() as connection:
        await connection.execute(
            text(
                """
                INSERT INTO source_documents (id, title, organization, document_type, source_url, license_notice)
                VALUES (CAST(:id AS uuid), '虚构资料', '测试机构', 'drug_label', 'https://example.invalid', 'test only')
                """
            ),
            {"id": source_id},
        )
        await connection.execute(
            text(
                """
                INSERT INTO document_versions
                  (id, source_document_id, version_label, effective_date, file_sha256, source_file_uri, parser_version)
                VALUES
                  (CAST(:id AS uuid), CAST(:source_id AS uuid), '2024.03', '2024-03-01', :file_hash, 'fixtures/alpanin/2024.03.md', 'markdown-v1')
                """
            ),
            {"id": version_id, "source_id": source_id, "file_hash": file_hash},
        )
    return source_id, version_id


@pytest.mark.asyncio
async def test_migrations_create_traceable_schema(test_database_url: str, database_engine: AsyncEngine):
    async with database_engine.connect() as connection:
        tables = set(
            (await connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))).scalars()
        )
        revision = (await connection.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()

    assert {
        "source_documents",
        "document_versions",
        "sections",
        "chunks",
        "ingestion_jobs",
        "index_versions",
        "index_document_versions",
        "chunk_embeddings",
        "evaluation_cases",
        "evaluation_runs",
        "evaluation_case_results",
        "query_audits",
    }.issubset(tables)
    assert revision == "0010_eval_dataset_governance"


@pytest.mark.asyncio
async def test_document_versions_preserve_history_and_reject_duplicate_hashes(database_engine: AsyncEngine):
    source_id, first_version_id = await create_source_and_version(database_engine)
    second_version_id = str(uuid4())

    async with database_engine.begin() as connection:
        await connection.execute(
            text(
                """
                INSERT INTO document_versions
                  (id, source_document_id, version_label, effective_date, file_sha256, source_file_uri, parser_version)
                VALUES
                  (CAST(:id AS uuid), CAST(:source_id AS uuid), '2024.04', '2024-04-01', :file_hash, 'fixtures/alpanin/2024.04.md', 'markdown-v1')
                """
            ),
            {"id": second_version_id, "source_id": source_id, "file_hash": "b" * 64},
        )

    async with database_engine.connect() as connection:
        async with connection.begin():
            with pytest.raises(IntegrityError, match="uq_document_version_source_hash"):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            """
                            INSERT INTO document_versions
                              (id, source_document_id, version_label, effective_date, file_sha256, source_file_uri, parser_version)
                            VALUES
                              (CAST(:id AS uuid), CAST(:source_id AS uuid), '2024.05', '2024-05-01', :file_hash, 'fixtures/duplicate.md', 'markdown-v1')
                            """
                        ),
                        {"id": str(uuid4()), "source_id": source_id, "file_hash": "a" * 64},
                    )

            with pytest.raises(DBAPIError, match="immutable"):
                async with connection.begin_nested():
                    await connection.execute(
                        text("UPDATE document_versions SET version_label = 'changed' WHERE id = CAST(:id AS uuid)"),
                        {"id": first_version_id},
                    )

    async with database_engine.connect() as connection:
        versions = (await connection.execute(text("SELECT version_label FROM document_versions ORDER BY effective_date"))).scalars().all()
    assert versions == ["2024.03", "2024.04"]


@pytest.mark.asyncio
async def test_chunks_cannot_cross_versions_or_reuse_citation_ids(database_engine: AsyncEngine):
    source_id, first_version_id = await create_source_and_version(database_engine)
    second_version_id = str(uuid4())
    first_section_id = str(uuid4())
    second_section_id = str(uuid4())

    async with database_engine.begin() as connection:
        await connection.execute(
            text(
                """
                INSERT INTO document_versions
                  (id, source_document_id, version_label, effective_date, file_sha256, source_file_uri, parser_version)
                VALUES
                  (CAST(:id AS uuid), CAST(:source_id AS uuid), '2024.04', '2024-04-01', :file_hash, 'fixtures/alpanin/2024.04.md', 'markdown-v1')
                """
            ),
            {"id": second_version_id, "source_id": source_id, "file_hash": "b" * 64},
        )
        for section_id, version_id, ordinal in ((first_section_id, first_version_id, 1), (second_section_id, second_version_id, 1)):
            await connection.execute(
                text(
                    """
                    INSERT INTO sections (id, document_version_id, ordinal, heading, section_path, page_start, page_end, text)
                    VALUES (CAST(:id AS uuid), CAST(:version_id AS uuid), :ordinal, '禁忌症', ARRAY['禁忌症'], 12, 12, '原文')
                    """
                ),
                {"id": section_id, "version_id": version_id, "ordinal": ordinal},
            )
        await connection.execute(
            text(
                """
                INSERT INTO chunks
                  (id, citation_id, document_version_id, section_id, ordinal, text, token_count, page_start, page_end)
                VALUES
                  (CAST(:id AS uuid), 'CIT-ALP-2024-4.3-P12', CAST(:version_id AS uuid), CAST(:section_id AS uuid), 1, '可回查原文', 5, 12, 12)
                """
            ),
            {"id": str(uuid4()), "version_id": first_version_id, "section_id": first_section_id},
        )

    async with database_engine.connect() as connection:
        async with connection.begin():
            with pytest.raises(IntegrityError, match="fk_chunk_section_same_version"):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            """
                            INSERT INTO chunks
                              (id, citation_id, document_version_id, section_id, ordinal, text, token_count)
                            VALUES
                              (CAST(:id AS uuid), 'CIT-CROSS-VERSION', CAST(:version_id AS uuid), CAST(:section_id AS uuid), 2, '错误关联', 4)
                            """
                        ),
                        {"id": str(uuid4()), "version_id": second_version_id, "section_id": first_section_id},
                    )

            with pytest.raises(IntegrityError, match="uq_chunk_citation_id"):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            """
                            INSERT INTO chunks
                              (id, citation_id, document_version_id, section_id, ordinal, text, token_count)
                            VALUES
                              (CAST(:id AS uuid), 'CIT-ALP-2024-4.3-P12', CAST(:version_id AS uuid), CAST(:section_id AS uuid), 2, '重复引用', 4)
                            """
                        ),
                        {"id": str(uuid4()), "version_id": first_version_id, "section_id": first_section_id},
                    )

            with pytest.raises(DBAPIError, match="immutable"):
                async with connection.begin_nested():
                    await connection.execute(text("UPDATE chunks SET text = '修改' WHERE citation_id = 'CIT-ALP-2024-4.3-P12'"))


@pytest.mark.asyncio
async def test_published_index_snapshots_are_immutable(database_engine: AsyncEngine):
    index_id = str(uuid4())
    _, document_version_id = await create_source_and_version(database_engine)
    async with database_engine.begin() as connection:
        await connection.execute(
            text(
                """
                INSERT INTO index_versions (id, label, status, chunking_config, embedding_config)
                VALUES (CAST(:id AS uuid), 'published-snapshot', 'building', '{}', '{}')
                """
            ),
            {"id": index_id},
        )
        await connection.execute(
            text(
                """
                INSERT INTO index_document_versions (index_version_id, document_version_id)
                VALUES (CAST(:index_id AS uuid), CAST(:document_version_id AS uuid))
                """
            ),
            {"index_id": index_id, "document_version_id": document_version_id},
        )
        await connection.execute(
            text("UPDATE index_versions SET status = 'published' WHERE id = CAST(:id AS uuid)"),
            {"id": index_id},
        )

    async with database_engine.connect() as connection:
        async with connection.begin():
            with pytest.raises(DBAPIError, match="immutable"):
                async with connection.begin_nested():
                    await connection.execute(
                        text("UPDATE index_versions SET label = 'changed' WHERE id = CAST(:id AS uuid)"), {"id": index_id}
                    )
            with pytest.raises(DBAPIError, match="immutable"):
                async with connection.begin_nested():
                    await connection.execute(text("DELETE FROM index_versions WHERE id = CAST(:id AS uuid)"), {"id": index_id})
            with pytest.raises(DBAPIError, match="immutable"):
                async with connection.begin_nested():
                    await connection.execute(
                        text("DELETE FROM index_document_versions WHERE index_version_id = CAST(:id AS uuid)"), {"id": index_id}
                    )
            with pytest.raises(DBAPIError, match="published index snapshots are immutable"):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            """
                            INSERT INTO index_document_versions (index_version_id, document_version_id)
                            VALUES (CAST(:index_id AS uuid), CAST(:document_version_id AS uuid))
                            """
                        ),
                        {"index_id": index_id, "document_version_id": document_version_id},
                    )


@pytest.mark.asyncio
async def test_chunk_embedding_must_belong_to_its_frozen_snapshot(database_engine: AsyncEngine):
    _, snapshotted_version_id = await create_source_and_version(database_engine, file_hash="c" * 64)
    _, excluded_version_id = await create_source_and_version(database_engine, file_hash="d" * 64)
    index_id = str(uuid4())
    excluded_section_id = str(uuid4())
    excluded_chunk_id = str(uuid4())
    vector = "[" + ",".join("0" for _ in range(4096)) + "]"

    async with database_engine.begin() as connection:
        await connection.execute(
            text(
                """
                INSERT INTO index_versions (id, label, status, chunking_config, embedding_config)
                VALUES (CAST(:id AS uuid), 'membership-check', 'building', '{}', '{}')
                """
            ),
            {"id": index_id},
        )
        await connection.execute(
            text(
                """
                INSERT INTO index_document_versions (index_version_id, document_version_id)
                VALUES (CAST(:index_id AS uuid), CAST(:document_version_id AS uuid))
                """
            ),
            {"index_id": index_id, "document_version_id": snapshotted_version_id},
        )
        await connection.execute(
            text(
                """
                INSERT INTO sections (id, document_version_id, ordinal, heading, section_path, text)
                VALUES (CAST(:id AS uuid), CAST(:version_id AS uuid), 1, '禁忌症', ARRAY['禁忌症'], '原文')
                """
            ),
            {"id": excluded_section_id, "version_id": excluded_version_id},
        )
        await connection.execute(
            text(
                """
                INSERT INTO chunks (id, citation_id, document_version_id, section_id, ordinal, text, token_count)
                VALUES (CAST(:id AS uuid), 'CIT-OUTSIDE-SNAPSHOT', CAST(:version_id AS uuid), CAST(:section_id AS uuid), 1, '原文', 1)
                """
            ),
            {"id": excluded_chunk_id, "version_id": excluded_version_id, "section_id": excluded_section_id},
        )

    async with database_engine.connect() as connection:
        async with connection.begin():
            with pytest.raises(DBAPIError, match="frozen by its index snapshot"):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            """
                            INSERT INTO chunk_embeddings (id, index_version_id, chunk_id, embedding, input_sha256)
                            VALUES (CAST(:id AS uuid), CAST(:index_id AS uuid), CAST(:chunk_id AS uuid), CAST(:embedding AS vector), :input_sha256)
                            """
                        ),
                        {
                            "id": str(uuid4()),
                            "index_id": index_id,
                            "chunk_id": excluded_chunk_id,
                            "embedding": vector,
                            "input_sha256": "e" * 64,
                        },
                    )
