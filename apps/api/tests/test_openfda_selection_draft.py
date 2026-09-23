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
