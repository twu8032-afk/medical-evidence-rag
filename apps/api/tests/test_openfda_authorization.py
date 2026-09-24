from datetime import date
from hashlib import sha256
import json
from pathlib import Path

import pytest

from app.ingestion.openfda_preflight import OpenFdaPreflightError, run_openfda_preflight
from app.registry.catalog import APPROVED_FOR_INTERNAL_RESEARCH, SourceRegistryEntry
from app.registry.openfda_pilot import (
    OpenFdaPilotAuthorizationError,
    authorize_openfda_record,
    load_openfda_authorized_pilot,
    load_openfda_embedding_authorization,
)


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
SOURCE_REGISTRY = REPOSITORY_ROOT / "docs" / "source-registry.json"
OPENFDA_PILOT_MANIFEST = REPOSITORY_ROOT / "docs" / "source-pilots" / "openfda-controlled-pilot-v1.json"


def cleaned_record(number: int) -> dict[str, object]:
    return {
        "source_record_number": number,
        "content_sha256": f"{number:x}" * 64,
        "retrieval_fields": {
            "boxed_warning": ["Use only after weighing known risks."],
            "dosage_and_administration": ["Take exactly as prescribed."],
        },
        "metadata": {
            "id": f"label-{number}",
            "set_id": f"set-{number}",
            "version": str(number),
            "effective_time": "20260923",
            "openfda": {"brand_name": [f"Example {number}"]},
        },
        "html_source_fields": {},
    }


def approved_registry_entry() -> SourceRegistryEntry:
    return SourceRegistryEntry(
        identifier="openfda-drug-label-snapshot-2026-09-20",
        source_system="openfda",
        local_path="OpenFDA",
        source_url="https://open.fda.gov/apis/drug/label/",
        retrieved_on=date(2026, 9, 20),
        snapshot_version="test-snapshot",
        integrity_strategy="test",
        content_format="openfda-drug-label-json",
        candidate_document_type="drug_label",
        approval_status=APPROVED_FOR_INTERNAL_RESEARCH,
        allowed_uses=frozenset({"ingest", "index", "display_excerpt"}),
        rights_basis_url="https://open.fda.gov/terms/",
        review_status="approved-test-only",
        review_notes="Synthetic test fixture.",
        direct_bulk_ingestion_prohibited=True,
        pilot_candidate=True,
    )


def write_selection_draft(tmp_path: Path) -> tuple[Path, Path, list[dict[str, object]]]:
    source = tmp_path / "data" / "openfda-cleaned" / "labels.ndjson"
    source.parent.mkdir(parents=True)
    records = [cleaned_record(number) for number in (1, 2, 3)]
    source.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    selected = []
    for record in records:
        metadata = record["metadata"]
        assert isinstance(metadata, dict)
        selected.append(
            {
                "candidate_key": f"data/openfda-cleaned/labels.ndjson#{record['source_record_number']}",
                "selection_status": "selected_pending_authorization",
                "source_file": "data/openfda-cleaned/labels.ndjson",
                "source_record_number": record["source_record_number"],
                "id": metadata["id"],
                "set_id": metadata["set_id"],
                "version": metadata["version"],
                "effective_time": metadata["effective_time"],
                "content_sha256": record["content_sha256"],
                "source_sha256": "a" * 64,
                "cleaner_version": "openfda-label-cleaner-v1",
            }
        )
    draft = tmp_path / "selection-draft.json"
    draft.write_text(
        json.dumps(
            {
                "not_for_clinical_validation": True,
                "ingestion_permitted": False,
                "records": selected,
            }
        ),
        encoding="utf-8",
    )
    return draft, source, selected


def write_authorized_manifest(tmp_path: Path, registry: Path, selected: list[dict[str, object]]) -> Path:
    candidate_pool = tmp_path / "candidate-pool.jsonl"
    candidate_pool.write_text('{"synthetic": "candidate-pool"}\n', encoding="utf-8")
    selection_draft = tmp_path / "selection-draft.json"
    selection_draft.write_text('{"synthetic": "selection-draft"}\n', encoding="utf-8")
    manifest = tmp_path / "authorized-pilot.json"
    manifest.write_text(
        json.dumps(
            {
                "not_for_clinical_validation": True,
                "authorization_status": "authorized_for_controlled_pilot",
                "ingestion_permitted": True,
                "authorized_uses": ["ingest", "index", "display_excerpt"],
                "prohibited_uses": [
                    "embedding",
                    "external_model_transmission",
                    "redistribute",
                    "clinical_validation",
                    "direct_bulk_ingestion",
                ],
                "license_notice": "Synthetic authorized OpenFDA pilot for tests only.",
                "source_snapshot": {
                    "registry_identifier": "openfda-drug-label-snapshot-2026-09-20",
                    "registry_sha256": sha256(registry.read_bytes()).hexdigest(),
                    "candidate_pool": candidate_pool.name,
                    "candidate_pool_sha256": sha256(candidate_pool.read_bytes()).hexdigest(),
                    "selection_draft": selection_draft.name,
                    "selection_draft_sha256": sha256(selection_draft.read_bytes()).hexdigest(),
                },
                "records": selected,
            }
        ),
        encoding="utf-8",
    )
    return manifest


def test_authorized_openfda_pilot_pins_registry_and_exact_record(tmp_path):
    draft, source, selected = write_selection_draft(tmp_path)
    registry = tmp_path / "source-registry.json"
    registry.write_text('{"synthetic": true}', encoding="utf-8")
    manifest = write_authorized_manifest(tmp_path, registry, selected)

    pilot = load_openfda_authorized_pilot(manifest, (approved_registry_entry(),), registry, tmp_path)
    selected_bytes = next(source.open("rb"))
    authorized = authorize_openfda_record(pilot, tmp_path, source, 1, selected_bytes)

    assert authorized.source_record_number == 1
    assert authorized.source_file == "data/openfda-cleaned/labels.ndjson"
    assert pilot.license_notice.startswith("Synthetic authorized")
    assert draft.exists()


def test_authorized_openfda_pilot_rejects_pending_manifest_and_tampered_record(tmp_path):
    _, source, selected = write_selection_draft(tmp_path)
    registry = tmp_path / "source-registry.json"
    registry.write_text('{"synthetic": true}', encoding="utf-8")
    manifest = write_authorized_manifest(tmp_path, registry, selected)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["authorization_status"] = "pending_license_review"
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(OpenFdaPilotAuthorizationError, match="not authorized"):
        load_openfda_authorized_pilot(manifest, (approved_registry_entry(),), registry, tmp_path)

    manifest = write_authorized_manifest(tmp_path, registry, selected)
    pilot = load_openfda_authorized_pilot(manifest, (approved_registry_entry(),), registry, tmp_path)
    tampered = json.loads(next(source.open("rb")))
    tampered["metadata"]["id"] = "changed-label"
    with pytest.raises(OpenFdaPilotAuthorizationError, match="does not match"):
        authorize_openfda_record(pilot, tmp_path, source, 1, json.dumps(tampered).encode("utf-8"))


def test_authorized_openfda_pilot_rejects_changed_candidate_pool(tmp_path):
    _, _, selected = write_selection_draft(tmp_path)
    registry = tmp_path / "source-registry.json"
    registry.write_text('{"synthetic": true}', encoding="utf-8")
    manifest = write_authorized_manifest(tmp_path, registry, selected)
    (tmp_path / "candidate-pool.jsonl").write_text('{"changed": true}\n', encoding="utf-8")

    with pytest.raises(OpenFdaPilotAuthorizationError, match="candidate_pool revision"):
        load_openfda_authorized_pilot(manifest, (approved_registry_entry(),), registry, tmp_path)


def test_authorized_openfda_pilot_rejects_embedding_without_a_separate_gate(tmp_path):
    _, _, selected = write_selection_draft(tmp_path)
    registry = tmp_path / "source-registry.json"
    registry.write_text('{"synthetic": true}', encoding="utf-8")
    manifest = write_authorized_manifest(tmp_path, registry, selected)
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    payload["authorized_uses"].append("embedding")
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(OpenFdaPilotAuthorizationError, match="authorize only"):
        load_openfda_authorized_pilot(manifest, (approved_registry_entry(),), registry, tmp_path)


def test_real_openfda_pilot_manifest_is_bounded_and_explicitly_excludes_embedding():
    required_artifacts = (
        SOURCE_REGISTRY,
        OPENFDA_PILOT_MANIFEST,
        REPOSITORY_ROOT / "data" / "openfda-pilot" / "selection" / "openfda-controlled-pilot-v1.draft.json",
        REPOSITORY_ROOT / "data" / "openfda-pilot" / "candidates" / "candidate-pool-balanced.jsonl",
        REPOSITORY_ROOT / "source" / "_registry" / "OpenFDA",
    )
    if not all(path.exists() for path in required_artifacts):
        pytest.skip("OpenFDA controlled-pilot artifacts are local inputs outside the repository.")

    from app.registry.catalog import load_source_registry

    registry_entries = load_source_registry(SOURCE_REGISTRY, registry_root=REPOSITORY_ROOT / "source" / "_registry")
    pilot = load_openfda_authorized_pilot(
        OPENFDA_PILOT_MANIFEST,
        registry_entries,
        SOURCE_REGISTRY,
        REPOSITORY_ROOT,
    )
    manifest = json.loads(OPENFDA_PILOT_MANIFEST.read_text(encoding="utf-8"))

    assert len(pilot.records) == 5
    assert manifest["authorized_uses"] == ["ingest", "index", "display_excerpt"]
    assert "embedding" in manifest["prohibited_uses"]
    assert "external_model_transmission" in manifest["prohibited_uses"]
    assert "direct_bulk_ingestion" in manifest["prohibited_uses"]


def test_real_openfda_embedding_authorization_is_bounded_and_explicit():
    manifest = json.loads(OPENFDA_PILOT_MANIFEST.read_text(encoding="utf-8"))
    authorization = manifest["embedding_authorization"]

    assert authorization["status"] == "authorized_for_controlled_pilot"
    assert authorization["scope"] == {
        "source": "openfda-controlled-pilot-v1",
        "record_count": 5,
        "chunk_count": 264,
        "records": "only the five records in this manifest",
    }
    assert authorization["provider"] == "siliconflow"
    assert authorization["api_base_url"] == "https://api.siliconflow.cn/v1/embeddings"
    assert authorization["model"] == "Qwen/Qwen3-Embedding-8B"
    assert authorization["dimensions"] == 4096
    assert authorization["external_model_transmission"] is True
    assert authorization["limits"] == {
        "max_embedding_chunks": 264,
        "max_embedding_requests": 264,
        "max_retry_per_request": 2,
        "cost_budget_usd": 2,
        "hard_stop_on_budget_exceeded": True,
        "allow_automatic_next_batch": False,
        "allow_full_rerun": False,
    }
    assert set(authorization["prohibited_uses"]) >= {
        "full_14_zip_embedding",
        "bulk_embedding",
        "embedding_unlisted_records",
        "clinical_validation",
        "medical_decision_support",
        "redistribution",
    }


def test_real_openfda_embedding_authorization_loads_as_a_separate_gate():
    required_artifacts = (
        SOURCE_REGISTRY,
        OPENFDA_PILOT_MANIFEST,
        REPOSITORY_ROOT / "source" / "_registry" / "OpenFDA",
    )
    if not all(path.exists() for path in required_artifacts):
        pytest.skip("OpenFDA controlled-pilot artifacts are local inputs outside the repository.")

    from app.registry.catalog import load_source_registry

    entries = load_source_registry(SOURCE_REGISTRY, registry_root=REPOSITORY_ROOT / "source" / "_registry")
    gate = load_openfda_embedding_authorization(
        OPENFDA_PILOT_MANIFEST,
        entries,
        SOURCE_REGISTRY,
        REPOSITORY_ROOT,
    )

    assert len(gate.records) == 5
    assert gate.provider == "siliconflow"
    assert gate.model == "Qwen/Qwen3-Embedding-8B"
    assert gate.dimensions == 4096
    assert (gate.max_embedding_chunks, gate.max_embedding_requests, gate.max_retry_per_request) == (264, 264, 2)
    assert gate.hard_stop_on_budget_exceeded is True


def test_pending_openfda_preflight_is_read_only_and_preserves_provenance(tmp_path):
    draft, source, selected = write_selection_draft(tmp_path)
    draft_before = draft.read_bytes()
    source_before = source.read_bytes()

    report = run_openfda_preflight(draft, tmp_path)

    assert draft.read_bytes() == draft_before
    assert source.read_bytes() == source_before
    assert report["authorization_status"] == "pending_license_review"
    assert report["database_accessed"] is False
    assert report["embedding_called"] is False
    assert len(report["records"]) == 3
    assert report["records"][0]["provenance"]["id"] == selected[0]["id"]
    assert report["records"][0]["title_source"] == "metadata.openfda.brand_name"
    assert report["records"][0]["cleaner_version_validation"] == "source-level provenance retained from the reviewed selection draft"


def test_pending_openfda_preflight_rejects_authorized_or_mismatched_drafts(tmp_path):
    draft, _, _ = write_selection_draft(tmp_path)
    payload = json.loads(draft.read_text(encoding="utf-8"))
    payload["ingestion_permitted"] = True
    draft.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(OpenFdaPreflightError, match="non-authorized"):
        run_openfda_preflight(draft, tmp_path)
