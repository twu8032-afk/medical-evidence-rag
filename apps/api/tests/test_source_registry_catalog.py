import json
from pathlib import Path

import pytest

from app.registry.catalog import SourceRegistryError, load_source_registry


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
REGISTRY_MANIFEST = REPOSITORY_ROOT / "docs" / "source-registry.json"
REGISTRY_ROOT = REPOSITORY_ROOT / "source" / "_registry"


def test_local_source_registry_defines_explicit_boundaries():
    entries = load_source_registry(REGISTRY_MANIFEST, registry_root=REGISTRY_ROOT)

    by_source = {entry.source_system: entry for entry in entries}
    assert by_source["clinicaltrials_gov"].pilot_candidate is True
    assert by_source["clinicaltrials_gov"].allowed_uses == {"ingest", "index", "display_excerpt"}
    assert "SHA-256" in by_source["clinicaltrials_gov"].integrity_strategy
    assert by_source["openfda"].direct_bulk_ingestion_prohibited is True
    assert by_source["openfda"].approval_status == "approved_for_internal_research"
    assert by_source["openfda"].allowed_uses == {"ingest", "index", "display_excerpt"}
    assert by_source["openfda"].pilot_candidate is True
    assert "Embedding" in by_source["openfda"].review_notes
    assert by_source["pmc"].approval_status == "pending_license_review"
    assert by_source["pmc"].pilot_candidate is False
    assert by_source["nmpa_udid"].candidate_document_type == "medical_device_identifier"


@pytest.mark.parametrize(
    ("entry_update", "message"),
    [
        ({"local_path": "../outside"}, "relative path inside"),
        ({"allowed_uses": ["index"]}, "may not be marked"),
        ({"source_system": "pmc", "approval_status": "approved_for_internal_research", "allowed_uses": ["ingest"]}, "article-level license"),
        ({"source_system": "openfda", "direct_bulk_ingestion_prohibited": False}, "direct bulk ingestion"),
    ],
)
def test_registry_rejects_unsafe_source_boundaries(tmp_path, entry_update, message):
    payload = json.loads(REGISTRY_MANIFEST.read_text(encoding="utf-8"))
    entry = payload["entries"][1]
    entry.update(entry_update)
    if entry_update.get("allowed_uses") == ["index"]:
        entry["approval_status"] = "pending_license_review"
        entry["pilot_candidate"] = False
    if entry_update.get("source_system") == "pmc":
        entry["local_path"] = "PMC"
        entry["rights_basis_url"] = "https://pmc.ncbi.nlm.nih.gov/about/faq/"
        entry["approval_status"] = "approved_for_internal_research"
    manifest = tmp_path / "registry.json"
    manifest.write_text(json.dumps({"entries": [entry]}), encoding="utf-8")

    with pytest.raises(SourceRegistryError, match=message):
        load_source_registry(manifest, registry_root=REGISTRY_ROOT)
