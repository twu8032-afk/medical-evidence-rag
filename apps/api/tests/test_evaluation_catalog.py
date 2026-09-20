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
