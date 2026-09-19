from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.models import DocumentType
from app.ingestion.service import DocumentImportCommand, DocumentImportError, import_markdown_document


FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "alpanin"


def import_command(filename: str, version_label: str, effective_date: date) -> DocumentImportCommand:
    return DocumentImportCommand(
        source_file_uri=f"alpanin/{filename}",
        source_bytes=(FIXTURES_ROOT / filename).read_bytes(),
        title="阿尔法宁片说明书（虚构演示资料）",
        organization="示例药品资料中心",
        document_type=DocumentType.DRUG_LABEL,
        source_url="https://example.invalid/documents/alpanin",
        license_notice="虚构演示资料，仅用于自动化测试和产品演示。",
        version_label=version_label,
        effective_date=effective_date,
        publication_date=None,
        language="zh-CN",
    )


@pytest.mark.asyncio
async def test_import_persists_traceable_markdown_sections_chunks_and_job(database_engine: AsyncEngine):
    result = await import_markdown_document(
        database_engine,
        import_command("2024.03.md", "2024.03", date(2024, 3, 1)),
    )

    assert result.status.value == "succeeded"
    assert result.document_version_status.value == "published"
    assert result.chunk_count == 2

    async with database_engine.connect() as connection:
        source_count = (await connection.execute(text("SELECT count(*) FROM source_documents"))).scalar_one()
        version = (
            await connection.execute(
                text("SELECT version_label, status FROM document_versions WHERE id = CAST(:id AS uuid)"),
                {"id": str(result.document_version_id)},
            )
        ).one()
        chunks = (
            await connection.execute(
                text("SELECT citation_id, page_start, source_locator FROM chunks ORDER BY ordinal")
            )
        ).all()
        job = (
            await connection.execute(
                text("SELECT status, document_version_id, index_version_id FROM ingestion_jobs WHERE id = CAST(:id AS uuid)"),
                {"id": str(result.ingestion_id)},
            )
        ).one()

    assert source_count == 1
    assert version == ("2024.03", "published")
    assert [(citation_id, page) for citation_id, page, _ in chunks] == [
        (chunks[0][0], 12),
        (chunks[1][0], 19),
    ]
    assert all(citation_id.startswith("CIT-") for citation_id, _, _ in chunks)
    assert all(locator["section_path"] for _, _, locator in chunks)
    assert job[0] == "succeeded"
    assert str(job[1]) == str(result.document_version_id)
    assert str(job[2]) == str(result.index_version_id)


@pytest.mark.asyncio
async def test_import_preserves_versions_and_records_duplicate_file_failure(database_engine: AsyncEngine):
    first = await import_markdown_document(
        database_engine,
        import_command("2023.06.md", "2023.06", date(2023, 6, 1)),
    )
    second = await import_markdown_document(
        database_engine,
        import_command("2024.03.md", "2024.03", date(2024, 3, 1)),
    )

    with pytest.raises(DocumentImportError, match="already been imported") as failure:
        await import_markdown_document(
            database_engine,
            import_command("2024.03.md", "2024.03", date(2024, 3, 1)),
        )

    assert failure.value.code == "duplicate_file"
    async with database_engine.connect() as connection:
        versions = (
            await connection.execute(text("SELECT version_label FROM document_versions ORDER BY effective_date"))
        ).scalars().all()
        source_count = (await connection.execute(text("SELECT count(*) FROM source_documents"))).scalar_one()
        jobs = (await connection.execute(text("SELECT status FROM ingestion_jobs ORDER BY started_at"))).scalars().all()

    assert first.document_version_id != second.document_version_id
    assert versions == ["2023.06", "2024.03"]
    assert source_count == 1
    assert jobs.count("succeeded") == 2
    assert jobs.count("failed") == 1


@pytest.mark.asyncio
async def test_invalid_markdown_records_failure_without_persisting_partial_evidence(database_engine: AsyncEngine):
    invalid = import_command("2023.06.md", "2024.invalid", date(2024, 1, 1))
    invalid = DocumentImportCommand(**{**invalid.__dict__, "source_bytes": b"<!-- page: 1 -->\nNo heading."})

    with pytest.raises(DocumentImportError, match="level-two") as failure:
        await import_markdown_document(database_engine, invalid)

    assert failure.value.code == "invalid_markdown"
    async with database_engine.connect() as connection:
        source_count = (await connection.execute(text("SELECT count(*) FROM source_documents"))).scalar_one()
        version_count = (await connection.execute(text("SELECT count(*) FROM document_versions"))).scalar_one()
        chunk_count = (await connection.execute(text("SELECT count(*) FROM chunks"))).scalar_one()
        job = (await connection.execute(text("SELECT status, error_code FROM ingestion_jobs"))).one()

    assert (source_count, version_count, chunk_count) == (0, 0, 0)
    assert job == ("failed", "invalid_markdown")
