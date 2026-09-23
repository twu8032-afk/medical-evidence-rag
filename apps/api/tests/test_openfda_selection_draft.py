import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest


SCRIPTS_DIR = Path(__file__).parents[3] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

REVIEW_PATH = SCRIPTS_DIR / "review_openfda.py"
REVIEW_SPEC = importlib.util.spec_from_file_location("review_openfda", REVIEW_PATH)
assert REVIEW_SPEC is not None and REVIEW_SPEC.loader is not None
review = importlib.util.module_from_spec(REVIEW_SPEC)
sys.modules[REVIEW_SPEC.name] = review
REVIEW_SPEC.loader.exec_module(review)

DRAFT_PATH = SCRIPTS_DIR / "create_openfda_selection_draft.py"
DRAFT_SPEC = importlib.util.spec_from_file_location("create_openfda_selection_draft", DRAFT_PATH)
assert DRAFT_SPEC is not None and DRAFT_SPEC.loader is not None
draft_tool = importlib.util.module_from_spec(DRAFT_SPEC)
DRAFT_SPEC.loader.exec_module(draft_tool)


PROJECT_ROOT = Path(__file__).parents[3]
CONTROLLED_PILOT_DRAFT = PROJECT_ROOT / "data" / "openfda-pilot" / "selection" / "openfda-controlled-pilot-v1.draft.json"
CONTROLLED_PILOT_POOL = PROJECT_ROOT / "data" / "openfda-pilot" / "candidates" / "candidate-pool-balanced.jsonl"
SOURCE_REGISTRY = PROJECT_ROOT / "docs" / "source-registry.json"
SELECTED_CANDIDATE_KEYS = {
    "data/openfda-cleaned/drug-label-0001-of-0014.ndjson#1",
    "data/openfda-cleaned/drug-label-0003-of-0014.ndjson#105",
    "data/openfda-cleaned/drug-label-0006-of-0014.ndjson#8",
    "data/openfda-cleaned/drug-label-0009-of-0014.ndjson#41",
    "data/openfda-cleaned/drug-label-0012-of-0014.ndjson#16",
}
REQUESTED_USES = ["internal_review", "ingest", "index", "retrieval", "display_excerpt", "evaluation"]
PROVENANCE_FIELDS = {
    "source_file",
    "source_record_number",
    "id",
    "set_id",
    "version",
    "effective_time",
    "content_sha256",
    "source_sha256",
    "cleaner_version",
}


def record() -> dict[str, object]:
    return {
        "source_record_number": 7,
        "content_sha256": "a" * 64,
        "retrieval_fields": {"boxed_warning": ["<p>Warning</p>"], "dosage_and_administration": ["<p>Dose</p>"]},
        "metadata": {
            "id": "label-id",
            "set_id": "set-id",
            "version": "3",
            "effective_time": "20260922",
            "openfda": {"brand_name": ["Example"]},
        },
        "html_source_fields": {"dosage_and_administration[0]": "<table><tr><th>Dose</th></tr><tr><td>5 mg</td></tr></table>"},
    }


def registry_payload() -> dict[str, object]:
    return {
        "schema_version": "v1",
        "entries": [
            {
                "identifier": "openfda-drug-label-snapshot-2026-09-20",
                "approval_status": "pending_license_review",
                "allowed_uses": [],
            }
        ],
    }


def write_fixture_set(tmp_path: Path) -> tuple[Path, Path, Path]:
    source = tmp_path / "labels.ndjson"
    source.write_text(json.dumps(record()) + "\n", encoding="utf-8")
    pool = tmp_path / "candidate-pool.jsonl"
    pool.write_text(
        json.dumps(
            {
                "source_file": source.name,
                "source_record_number": 7,
                "title": "Example",
                "id": "label-id",
                "set_id": "set-id",
                "version": "3",
                "effective_time": "20260922",
                "source_sha256": "b" * 64,
                "cleaner_version": "openfda-label-cleaner-v1",
                "signal_fields": ["boxed_warning", "dosage_and_administration"],
                "has_html_table": True,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    entries = review.read_candidate_pool(pool, project_root=tmp_path)
    review_dir = tmp_path / "reviews"
    review.write_candidate_reviews(review_dir, review.render_candidate_reviews(entries))
    registry = tmp_path / "source-registry.json"
    registry.write_text(json.dumps(registry_payload()), encoding="utf-8")
    return pool, review_dir, registry


def test_selection_draft_is_pinned_non_runnable_and_preserves_reviewed_provenance(tmp_path):
    pool, review_dir, registry = write_fixture_set(tmp_path)
    before_pool = hashlib.sha256(pool.read_bytes()).hexdigest()
    before_review = hashlib.sha256((review_dir / "labels-record-000007.md").read_bytes()).hexdigest()

    draft = draft_tool.build_selection_draft(pool, review_dir, registry, project_root=tmp_path)

    assert hashlib.sha256(pool.read_bytes()).hexdigest() == before_pool
    assert hashlib.sha256((review_dir / "labels-record-000007.md").read_bytes()).hexdigest() == before_review
    assert draft["draft_status"] == "requires_human_selection_and_license_review"
    assert draft["ingestion_permitted"] is False
    assert draft["source_snapshot"]["registry_approval_status"] == "pending_license_review"
    assert draft["source_snapshot"]["candidate_pool_sha256"] == before_pool
    selected = draft["records"][0]
    assert selected["candidate_key"] == "labels.ndjson#7"
    assert selected["content_sha256"] == "a" * 64
    assert selected["source_sha256"] == "b" * 64
    assert selected["cleaner_version"] == "openfda-label-cleaner-v1"
    assert selected["selection_status"] == "pending_human_selection"
    assert selected["requested_uses"] == []
    assert selected["requested_uses_status"] == "not_requested"


def test_selection_draft_rejects_missing_or_mismatched_review_provenance(tmp_path):
    pool, review_dir, registry = write_fixture_set(tmp_path)
    review_path = review_dir / "labels-record-000007.md"
    review_path.write_text(review_path.read_text(encoding="utf-8").replace("- source_sha256: " + "b" * 64, "- source_sha256: wrong"), encoding="utf-8")

    with pytest.raises(ValueError, match="Review provenance mismatch"):
        draft_tool.build_selection_draft(pool, review_dir, registry, project_root=tmp_path)


def test_selection_draft_refuses_to_overwrite_existing_draft(tmp_path):
    pool, review_dir, registry = write_fixture_set(tmp_path)
    output = tmp_path / "selection-draft.json"
    output.write_text("existing", encoding="utf-8")
    draft = draft_tool.build_selection_draft(pool, review_dir, registry, project_root=tmp_path)

    with pytest.raises(ValueError, match="will not be overwritten"):
        draft_tool.write_draft(output, draft)


def test_historical_openfda_selection_draft_keeps_pending_review_provenance():
    required_artifacts = (CONTROLLED_PILOT_DRAFT, CONTROLLED_PILOT_POOL, SOURCE_REGISTRY)
    if not all(path.exists() for path in required_artifacts):
        pytest.skip("Controlled-pilot artifacts are local, ignored review inputs.")

    draft = json.loads(CONTROLLED_PILOT_DRAFT.read_text(encoding="utf-8"))
    pool_keys = {
        f"{entry['source_file']}#{entry['source_record_number']}"
        for line in CONTROLLED_PILOT_POOL.read_text(encoding="utf-8").splitlines()
        if line
        for entry in [json.loads(line)]
    }
    selected = [record for record in draft["records"] if record["selection_status"] == "selected_pending_authorization"]

    assert {record["candidate_key"] for record in selected} == SELECTED_CANDIDATE_KEYS
    assert len(selected) == 5
    assert all(record["candidate_key"] in pool_keys for record in selected)
    assert all(record["selection_status"] == "not_selected" for record in draft["records"] if record not in selected)
    assert draft["ingestion_permitted"] is False
    assert draft["source_snapshot"]["registry_approval_status"] == "pending_license_review"

    for record in selected:
        assert all(record[field] not in (None, "") for field in PROVENANCE_FIELDS)
        assert record["selection_rationale"]
        assert record["requested_uses"] == REQUESTED_USES
        assert record["requested_uses_status"] == "pending_internal_authorization_not_approved"
        assert record["reviewer"] == "SanMuLi"
        assert record["reviewed_on"] == "2026-09-23"
        review = record["terms_and_use_review"]
        assert review["official_sources_reviewed"]
        assert all(source["url"].startswith("https://open.fda.gov/") for source in review["official_sources_reviewed"])
        assert review["third_party_exception_noted"] is True
        assert review["attribution_request_noted"] is True
        assert review["drug_label_disclaimer_reviewed"] is True
        assert review["unvalidated_data_warning_noted"] is True
        assert review["current_distribution_label_warning_noted"] is True
        assert review["project_authorization"] == {
            "registry_approval_status": "pending_license_review",
            "ingestion_permitted": False,
        }

    registry = json.loads(SOURCE_REGISTRY.read_text(encoding="utf-8"))
    openfda = next(entry for entry in registry["entries"] if entry["identifier"] == draft["source_snapshot"]["registry_identifier"])
    assert openfda["approval_status"] == "approved_for_internal_research"
    assert openfda["allowed_uses"] == ["ingest", "index", "display_excerpt"]
    assert openfda["pilot_candidate"] is True
    assert openfda["direct_bulk_ingestion_prohibited"] is True


def test_selection_tooling_does_not_call_database_or_embedding_workflows():
    tooling_source = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (SCRIPTS_DIR / "create_openfda_selection_draft.py", SCRIPTS_DIR / "review_openfda.py")
    ).lower()

    assert "openfda_pilot_cli" not in tooling_source
    assert "embedding" not in tooling_source
    assert "sessionmaker" not in tooling_source
