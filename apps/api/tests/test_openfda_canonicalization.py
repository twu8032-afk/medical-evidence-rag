import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ingestion.service import OpenFdaImportCommand, import_openfda_label
from app.ingestion.openfda import (
    OpenFdaCanonicalizationError,
    chunk_openfda_label,
    parse_cleaned_openfda_record,
)


def cleaned_label() -> dict[str, object]:
    return {
        "source_record_number": 4,
        "retrieval_fields": {
            "boxed_warning": ["Use only when benefits outweigh risks."],
            "dosage_and_administration": ["Administer exactly as stated in the approved label."],
            "adverse_reactions_table": [["Reaction", "Rate"], ["Nausea", "10%"], ["Headache", "5%"]],
            "clinical_studies": ["Dose Response 10 mg 80%"],
        },
        "metadata": {
            "id": "label-id-123",
            "set_id": "set-id-456",
            "version": "7",
            "effective_time": "20260920",
            "openfda": {"brand_name": ["ExampleBrand"]},
        },
        "html_source_fields": {
            "clinical_studies[0]": (
                "<table><tr><th>Dose</th><th>Response</th></tr>"
                "<tr><td>10 mg</td><td>80%</td></tr></table>"
            )
        },
    }


def test_canonicalizer_preserves_sections_tables_and_field_locators():
    label = parse_cleaned_openfda_record(cleaned_label())

    assert label.title == "ExampleBrand"
    assert label.label_id == "label-id-123"
    assert label.effective_date.isoformat() == "2026-09-20"
    assert [section.section_path for section in label.sections] == [
        ("Boxed warning",),
        ("Dosage and administration",),
        ("Adverse reactions",),
        ("Clinical studies",),
    ]
    table_sections = [section for section in label.sections if section.content_type == "table"]
    assert table_sections[0].blocks[0].text == "Reaction | Rate\nNausea | 10%\nHeadache | 5%"
    assert table_sections[1].blocks[0].text == "Dose | Response\n10 mg | 80%"
    assert table_sections[1].blocks[0].locator["field"] == "clinical_studies"


def test_chunker_keeps_table_rows_with_repeated_header_and_traceability():
    label = parse_cleaned_openfda_record(cleaned_label())

    chunks = chunk_openfda_label(label, token_limit=7, overlap_tokens=1)
    table_chunks = [chunk for chunk in chunks if chunk.content_type == "table"]

    assert len(table_chunks) >= 3
    assert all(chunk.source_locator["header_repeated"] is True for chunk in table_chunks)
    assert any("Reaction | Rate\nNausea | 10%" == chunk.text for chunk in table_chunks)
    assert any("Reaction | Rate\nHeadache | 5%" == chunk.text for chunk in table_chunks)
    assert all(chunk.source_locator["source_record_number"] == 4 for chunk in chunks)


def test_canonicalizer_requires_stable_openfda_version_metadata():
    payload = cleaned_label()
    payload["metadata"] = {"id": "label-id-123", "set_id": "set-id-456", "version": "7"}

    with pytest.raises(OpenFdaCanonicalizationError, match="effective_time"):
        parse_cleaned_openfda_record(payload)


@pytest.mark.asyncio
async def test_selected_openfda_label_imports_as_traceable_published_evidence(database_engine: AsyncEngine):
    source_bytes = json.dumps(cleaned_label()).encode("utf-8")
    result = await import_openfda_label(
        database_engine,
        OpenFdaImportCommand(
            source_file_uri="data/openfda-pilot/examplebrand-label-id-123.ndjson",
            source_sha256="a" * 64,
            source_bytes=source_bytes,
            license_notice="Synthetic OpenFDA label used only for automated ingestion tests.",
            token_limit=7,
            overlap_tokens=1,
        ),
    )

    assert result.status.value == "succeeded"
    assert result.document_version_status.value == "published"
    assert result.chunk_count is not None and result.chunk_count >= 5
    async with database_engine.connect() as connection:
        document = (
            await connection.execute(
                text(
                    "SELECT document_type, organization, version_label, parser_version "
                    "FROM source_documents JOIN document_versions ON source_documents.id = document_versions.source_document_id"
                )
            )
        ).one()
        table_locator = (
            await connection.execute(text("SELECT source_locator FROM chunks WHERE source_locator->>'block_type' = 'table' LIMIT 1"))
        ).scalar_one()
        config = (await connection.execute(text("SELECT chunking_config FROM index_versions"))).scalar_one()
        manifest = (await connection.execute(text("SELECT input_manifest FROM ingestion_jobs"))).scalar_one()

    assert document == ("drug_label", "U.S. Food and Drug Administration (OpenFDA)", "7-20260920", "openfda-canonical-v1")
    assert table_locator["label_id"] == "label-id-123"
    assert table_locator["field"] in {"adverse_reactions_table", "clinical_studies"}
    assert config["strategy"] == "openfda-block-token-v1"
    assert manifest["source_sha256"] == "a" * 64


@pytest.mark.asyncio
async def test_openfda_import_rejects_an_invalid_original_source_checksum(database_engine: AsyncEngine):
    with pytest.raises(ValueError, match="source_sha256"):
        await import_openfda_label(
            database_engine,
            OpenFdaImportCommand(
                source_file_uri="data/openfda-pilot/invalid.ndjson",
                source_sha256="not-a-sha256",
                source_bytes=json.dumps(cleaned_label()).encode("utf-8"),
                license_notice="Synthetic test label.",
            ),
        )
