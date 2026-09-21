from app.db.models import AnswerStatus
from app.evaluation.catalog import load_fixture_dataset


def test_clinical_trials_pilot_is_an_approved_runnable_dataset():
    dataset = load_fixture_dataset("clinicaltrials-registration-pilot", "v1")

    assert dataset.scope == "authorized-source-evaluation"
    assert dataset.annotation_version == "clinicaltrials-registration-pilot-v1"
    assert dataset.annotation_protocol_version == "v1"
    assert dataset.not_for_clinical_validation is True
    assert len(dataset.cases) == 12
    assert dataset.quality_gate == {
        "minimum_case_count": 12,
        "required_categories": [
            "fact_retrieval",
            "term_retrieval",
            "multi_evidence",
            "no_answer",
            "out_of_scope",
        ],
    }
    assert {case.category for case in dataset.cases} == set(dataset.quality_gate["required_categories"])
    assert all(case.review_status == "approved" for case in dataset.cases)
    assert all(case.annotator_id != case.reviewer_id for case in dataset.cases)


def test_clinical_trials_pilot_uses_structured_citations_and_safe_refusals():
    dataset = load_fixture_dataset("clinicaltrials-registration-pilot", "v1")
    refusal_cases = [
        case
        for case in dataset.cases
        if case.expected_status in {AnswerStatus.INSUFFICIENT_EVIDENCE, AnswerStatus.OUT_OF_SCOPE}
    ]
    cited_cases = [case for case in dataset.cases if case not in refusal_cases]

    assert {case.expected_status for case in refusal_cases} == {
        AnswerStatus.INSUFFICIENT_EVIDENCE,
        AnswerStatus.OUT_OF_SCOPE,
    }
    assert all(case.expected_answer is None and not case.evidence_selectors for case in refusal_cases)
    assert all(case.filters["document_type"] == "clinical_trial_registration" for case in dataset.cases)
    assert all(
        isinstance(selector["source_locator"], dict) and selector["source_locator"]
        for case in cited_cases
        for selector in case.evidence_selectors
    )
    assert all(
        selector["grade"] == 3
        for case in cited_cases
        for selector in case.evidence_selectors
    )
