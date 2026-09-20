import json

import pytest

from app.db.models import AnswerStatus
from app.evaluation.catalog import EvaluationDatasetError, load_dataset, load_fixture_dataset


def test_demo_baseline_is_versioned_and_explicitly_not_clinical_validation():
    dataset = load_fixture_dataset("demo-baseline", "v1")

    assert dataset.name == "demo-baseline"
    assert dataset.version == "v1"
    assert dataset.scope == "demo-baseline"
    assert dataset.not_for_clinical_validation is True
    assert {case.category for case in dataset.cases} == {
        "fact_retrieval",
        "term_retrieval",
        "multi_evidence",
        "no_answer",
        "version_difference",
        "out_of_scope",
    }
    assert next(case for case in dataset.cases if case.category == "out_of_scope").expected_status == AnswerStatus.OUT_OF_SCOPE


def test_dataset_rejects_demo_scope_without_clinical_validation_guard(tmp_path):
    manifest = {
        "name": "unsafe-demo",
        "version": "v1",
        "scope": "demo-baseline",
        "annotation_version": "v1",
        "not_for_clinical_validation": False,
        "cases": [
            {
                "category": "no_answer",
                "question": "没有资料怎么办？",
                "expected_status": "insufficient_evidence",
                "expected_answer": None,
                "evidence_selectors": [],
                "filters": {},
                "notes": None,
            }
        ],
    }
    path = tmp_path / "unsafe.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(EvaluationDatasetError, match="forbid clinical validation"):
        load_dataset(path)


def test_dataset_rejects_ungraded_or_malformed_evidence_selector(tmp_path):
    manifest = {
        "name": "bad-selector",
        "version": "v1",
        "scope": "test",
        "annotation_version": "v1",
        "not_for_clinical_validation": True,
        "cases": [
            {
                "category": "fact_retrieval",
                "question": "禁忌症是什么？",
                "expected_status": "answered",
                "expected_answer": "示例",
                "evidence_selectors": [{"version": "2024.03", "section": "4.3 禁忌症", "page": 12}],
                "filters": {},
                "notes": None,
            }
        ],
    }
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(EvaluationDatasetError, match="evidence_selectors"):
        load_dataset(path)


def authorized_source_manifest() -> dict[str, object]:
    return {
        "name": "authorized-source-pilot",
        "version": "v1",
        "scope": "authorized-source-evaluation",
        "annotation_version": "authorized-source-pilot-v1",
        "annotation_protocol_version": "v1",
        "not_for_clinical_validation": True,
        "source_snapshot": {
            "registry_schema_version": "v1",
            "registry_sha256": "a" * 64,
            "source_identifiers": ["clinicaltrials-api-sample-2026-09-20"],
        },
        "quality_gate": {"minimum_case_count": 1, "required_categories": ["term_retrieval"]},
        "cases": [
            {
                "category": "term_retrieval",
                "question": "What condition does the registry record cover?",
                "expected_status": "answered",
                "expected_answer": "The record identifies erysipelas as the condition.",
                "evidence_selectors": [
                    {
                        "version": "2014-02-07",
                        "section": "Conditions",
                        "source_locator": {"module": "conditionsModule", "field": "conditions"},
                        "grade": 3,
                    }
                ],
                "filters": {"document_type": "clinical_trial_registration"},
                "notes": "Registry record verification only; not a treatment recommendation.",
                "annotator_id": "annotator-001",
                "reviewer_id": "reviewer-001",
                "reviewed_on": "2026-09-20",
                "review_status": "approved",
            }
        ],
    }


def test_authorized_source_dataset_requires_frozen_provenance_and_independent_review(tmp_path):
    path = tmp_path / "authorized.json"
    path.write_text(json.dumps(authorized_source_manifest()), encoding="utf-8")

    dataset = load_dataset(path)

    assert dataset.scope == "authorized-source-evaluation"
    assert dataset.not_for_clinical_validation is True
    assert dataset.source_snapshot["source_identifiers"] == ["clinicaltrials-api-sample-2026-09-20"]
    assert dataset.cases[0].review_status == "approved"


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("source_snapshot", None, "source_snapshot"),
        ("quality_gate", None, "quality_gate"),
        ("not_for_clinical_validation", False, "forbid clinical validation"),
    ],
)
def test_authorized_source_dataset_rejects_missing_governance_fields(tmp_path, field, value, message):
    manifest = authorized_source_manifest()
    manifest[field] = value
    path = tmp_path / "invalid-authorized.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(EvaluationDatasetError, match=message):
        load_dataset(path)


def test_authorized_source_dataset_rejects_self_review(tmp_path):
    manifest = authorized_source_manifest()
    manifest["cases"][0]["reviewer_id"] = "annotator-001"
    path = tmp_path / "self-review.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(EvaluationDatasetError, match="independent reviewer"):
        load_dataset(path)
