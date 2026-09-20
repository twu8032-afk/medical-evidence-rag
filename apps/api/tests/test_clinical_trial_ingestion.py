from datetime import date
from hashlib import sha256
import json

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.ingestion.clinical_trials import parse_clinical_trial_document
from app.ingestion.service import DocumentImportError, import_clinical_trial_document
from app.registry.pilot import PilotRecord


def _source_bytes() -> bytes:
    payload = {
        "protocolSection": {
            "identificationModule": {
                "nctId": "NCT00000001",
                "briefTitle": "Synthetic protocol record",
                "officialTitle": "Synthetic ClinicalTrials.gov protocol record for automated tests",
                "organization": {"fullName": "Test Registry Sponsor"},
            },
            "statusModule": {"overallStatus": "COMPLETED", "lastUpdatePostDateStruct": {"date": "2026-09-20"}},
            "descriptionModule": {"briefSummary": "Synthetic source text for parser verification."},
            "conditionsModule": {"conditions": ["Synthetic condition"]},
            "designModule": {"studyType": "INTERVENTIONAL", "phases": ["PHASE2"]},
            "armsInterventionsModule": {
                "interventions": [{"type": "DRUG", "name": "Synthetic intervention", "description": "Source-provided text."}]
            },
            "outcomesModule": {"primaryOutcomes": [{"measure": "Synthetic outcome", "timeFrame": "Day 30"}]},
            "eligibilityModule": {"eligibilityCriteria": "Synthetic eligibility criteria."},
        }
    }
    return json.dumps(payload).encode("utf-8")


def _pilot_record(source_bytes: bytes) -> PilotRecord:
    return PilotRecord(
        nct_id="NCT00000001",
        registry_identifier="clinicaltrials-test-source",
        local_path="ClinicalTrials/NCT00000001.json",
        source_url="https://clinicaltrials.gov/study/NCT00000001",
        upstream_last_updated="2026-09-20",
        sha256=sha256(source_bytes).hexdigest(),
    )


def test_parser_preserves_structured_source_fields_and_locators():
    record = parse_clinical_trial_document(_source_bytes())

    assert record.nct_id == "NCT00000001"
    assert record.title == "Synthetic protocol record"
    assert record.organization == "Test Registry Sponsor"
    assert record.last_updated == "2026-09-20"
    assert any(chunk.section_path == ("Primary outcomes",) for chunk in record.chunks)
    assert any(chunk.source_locator == {"module": "eligibilityModule", "field": "eligibilityCriteria"} for chunk in record.chunks)


@pytest.mark.asyncio
async def test_import_publishes_checksum_pinned_clinical_trial_record(database_engine: AsyncEngine):
    source_bytes = _source_bytes()
    result = await import_clinical_trial_document(database_engine, _pilot_record(source_bytes), source_bytes)

    assert result.status.value == "succeeded"
    assert result.document_version_status.value == "published"
    assert result.chunk_count is not None and result.chunk_count >= 5
    async with database_engine.connect() as connection:
        document = (
            await connection.execute(
                text(
                    "SELECT document_type, version_label, effective_date, parser_version "
                    "FROM source_documents JOIN document_versions ON source_documents.id = document_versions.source_document_id"
                )
            )
        ).one()
        locator = (await connection.execute(text("SELECT source_locator FROM chunks WHERE page_start IS NULL LIMIT 1"))).scalar_one()

    assert document == ("clinical_trial_registration", "2026-09-20", date(2026, 9, 20), "clinicaltrials-json-v1")
    assert locator["module"]


@pytest.mark.asyncio
async def test_import_rejects_changed_source_before_creating_a_job(database_engine: AsyncEngine):
    source_bytes = _source_bytes()
    changed_source = source_bytes.replace(b"Synthetic protocol record", b"Changed protocol record")

    with pytest.raises(DocumentImportError, match="frozen pilot checksum") as failure:
        await import_clinical_trial_document(database_engine, _pilot_record(source_bytes), changed_source)

    assert failure.value.code == "source_checksum_mismatch"
    async with database_engine.connect() as connection:
        job_count = (await connection.execute(text("SELECT count(*) FROM ingestion_jobs"))).scalar_one()
    assert job_count == 0
