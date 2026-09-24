import hashlib
import json
from pathlib import Path

from app.db.models import AnswerStatus
from app.evaluation.catalog import load_fixture_dataset


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


def test_openfda_controlled_pilot_fixture_is_frozen_and_non_clinical():
    dataset = load_fixture_dataset("openfda-controlled-pilot", "v1")

    assert dataset.scope == "authorized-source-evaluation"
    assert dataset.annotation_version == "openfda-controlled-pilot-v1"
    assert dataset.annotation_protocol_version == "v1"
    assert dataset.not_for_clinical_validation is True
    assert len(dataset.cases) == 8
    assert dataset.quality_gate == {
        "minimum_case_count": 8,
        "required_categories": [
            "fact_retrieval",
            "term_retrieval",
            "multi_evidence",
            "no_answer",
            "out_of_scope",
        ],
    }


def test_openfda_fixture_covers_all_five_authorized_records_and_real_provenance():
    dataset = load_fixture_dataset("openfda-controlled-pilot", "v1")
    snapshot = dataset.source_snapshot
    assert snapshot is not None

    expected_records = {
        ("data/openfda-cleaned/drug-label-0001-of-0014.ndjson", 1, "38-20250814"),
        ("data/openfda-cleaned/drug-label-0003-of-0014.ndjson", 105, "4-20220113"),
        ("data/openfda-cleaned/drug-label-0006-of-0014.ndjson", 8, "9-20230501"),
        ("data/openfda-cleaned/drug-label-0009-of-0014.ndjson", 41, "7-20241010"),
        ("data/openfda-cleaned/drug-label-0012-of-0014.ndjson", 16, "4-20180129"),
    }
    actual_records = {
        (record["source_file"], record["source_record_number"], record["version"])
        for record in snapshot["records"]
    }
    assert actual_records == expected_records
    assert len(actual_records) == 5

    cited_cases = [case for case in dataset.cases if case.evidence_selectors]
    assert all(case.review_status == "approved" for case in dataset.cases)
    assert all(case.annotator_id != case.reviewer_id for case in dataset.cases)
    assert all(
        selector["version"] in {record[2] for record in expected_records}
        and isinstance(selector["source_locator"], dict)
        and selector["source_locator"].get("source_record_number") in {1, 8, 16, 41, 105}
        for case in cited_cases
        for selector in case.evidence_selectors
    )


def test_openfda_fixture_pins_repository_hashes_and_preserves_table_selector():
    dataset = load_fixture_dataset("openfda-controlled-pilot", "v1")
    snapshot = dataset.source_snapshot
    assert snapshot is not None

    registry_hash = hashlib.sha256((REPOSITORY_ROOT / "docs/source-registry.json").read_bytes()).hexdigest()
    manifest_hash = hashlib.sha256(
        (REPOSITORY_ROOT / "docs/source-pilots/openfda-controlled-pilot-v1.json").read_bytes()
    ).hexdigest()
    draft_hash = hashlib.sha256(
        (REPOSITORY_ROOT / "data/openfda-pilot/selection/openfda-controlled-pilot-v1.draft.json").read_bytes()
    ).hexdigest()
    candidate_pool_hash = hashlib.sha256(
        (REPOSITORY_ROOT / "data/openfda-pilot/candidates/candidate-pool-balanced.jsonl").read_bytes()
    ).hexdigest()

    assert snapshot["registry_sha256"] == registry_hash
    assert snapshot["pilot_manifest_sha256"] == manifest_hash
    assert snapshot["selection_draft_sha256"] == draft_hash
    assert snapshot["candidate_pool_sha256"] == candidate_pool_hash

    table_cases = [
        case
        for case in dataset.cases
        if any(selector["source_locator"].get("block_type") == "table" for selector in case.evidence_selectors)
    ]
    assert len(table_cases) == 1
    table_selector = table_cases[0].evidence_selectors[0]
    assert table_selector["section"] == "Dosage and administration"
    assert table_selector["source_locator"]["field"] == "dosage_and_administration_table"
    assert table_selector["source_locator"]["header_repeated"] is True


def test_openfda_fixture_keeps_refusal_cases_uncited_and_non_embedding():
    dataset = load_fixture_dataset("openfda-controlled-pilot", "v1")

    refusal_cases = [
        case
        for case in dataset.cases
        if case.expected_status in {AnswerStatus.INSUFFICIENT_EVIDENCE, AnswerStatus.OUT_OF_SCOPE}
    ]
    assert {case.category for case in refusal_cases} == {"no_answer", "out_of_scope"}
    assert all(case.expected_answer is None and not case.evidence_selectors for case in refusal_cases)

    fixture = json.loads(
        (REPOSITORY_ROOT / "apps/api/fixtures/evaluation/openfda-controlled-pilot-v1.json").read_text(
            encoding="utf-8"
        )
    )
    serialized = json.dumps(fixture, ensure_ascii=False).casefold()
    assert "embedding" not in serialized
    assert "vector" not in serialized
