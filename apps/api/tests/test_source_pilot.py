import json
from pathlib import Path

import pytest

from app.registry.catalog import load_source_registry
from app.registry.pilot import PilotSelectionError, load_pilot_selection


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
REGISTRY_ROOT = REPOSITORY_ROOT / "source" / "_registry"
REGISTRY_MANIFEST = REPOSITORY_ROOT / "docs" / "source-registry.json"
PILOT_MANIFEST = REPOSITORY_ROOT / "docs" / "source-pilots" / "clinicaltrials-v1.json"


def _registry_entries():
    return load_source_registry(REGISTRY_MANIFEST, registry_root=REGISTRY_ROOT)


def test_clinical_trials_pilot_is_authorized_and_checksum_pinned():
    pilot = load_pilot_selection(PILOT_MANIFEST, _registry_entries(), registry_root=REGISTRY_ROOT)

    assert pilot.name == "clinicaltrials-structured-source-pilot"
    assert pilot.version == "v1"
    assert pilot.not_for_clinical_validation is True
    assert [record.nct_id for record in pilot.records] == [
        "NCT01059123",
        "NCT01092676",
        "NCT02853292",
        "NCT04082598",
        "NCT05165212",
    ]


@pytest.mark.parametrize(
    ("record_update", "message"),
    [
        ({"sha256": "0" * 64}, "checksum does not match"),
        ({"source_url": "https://example.invalid/not-a-study"}, "canonical ClinicalTrials.gov"),
        ({"nct_id": "NCT123"}, "NCT########"),
        ({"registry_identifier": "pmc-pdf-candidate-set-2026-09-20"}, "approved source"),
    ],
)
def test_pilot_rejects_invalid_or_unauthorized_records(tmp_path, record_update, message):
    payload = json.loads(PILOT_MANIFEST.read_text(encoding="utf-8"))
    payload["records"][0].update(record_update)
    manifest = tmp_path / "pilot.json"
    manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(PilotSelectionError, match=message):
        load_pilot_selection(manifest, _registry_entries(), registry_root=REGISTRY_ROOT)
