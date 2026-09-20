import hashlib
import json
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
DRAFT_PATH = REPOSITORY_ROOT / "docs" / "evaluation-pilots" / "clinicaltrials-registration-pilot-v1.draft.json"
REGISTRY_PATH = REPOSITORY_ROOT / "docs" / "source-registry.json"
PILOT_PATH = REPOSITORY_ROOT / "docs" / "source-pilots" / "clinicaltrials-v1.json"


def test_clinical_trials_annotation_draft_is_pinned_and_not_runnable():
    draft = json.loads(DRAFT_PATH.read_text(encoding="utf-8"))
    source_pilot = json.loads(PILOT_PATH.read_text(encoding="utf-8"))
    registry_sha256 = hashlib.sha256(REGISTRY_PATH.read_bytes()).hexdigest()

    assert draft["scope"] == "authorized-source-annotation-draft"
    assert draft["draft_status"] == "requires_human_annotation_and_independent_review"
    assert draft["not_for_clinical_validation"] is True
    assert draft["readiness"]["runnable"] is False
    assert set(draft["readiness"]["blocked_categories"]) == {"version_difference", "source_conflict"}
    assert draft["source_snapshot"]["registry_sha256"] == registry_sha256
    assert draft["source_snapshot"]["source_identifiers"] == ["clinicaltrials-api-sample-2026-09-20"]

    source_records = {(record["nct_id"], record["upstream_last_updated"]) for record in source_pilot["records"]}
    draft_records = {(record["nct_id"], record["version"]) for record in draft["source_snapshot"]["records"]}
    assert draft_records == source_records
    assert len(draft["cases"]) == draft["readiness"]["target_case_count"] == 12
    assert {case["category"] for case in draft["cases"]} == {
        "fact_retrieval",
        "term_retrieval",
        "multi_evidence",
        "no_answer",
        "out_of_scope",
    }
    assert {case["annotation_status"] for case in draft["cases"]} == {"pending_annotation"}
    assert len({case["case_id"] for case in draft["cases"]}) == len(draft["cases"])
