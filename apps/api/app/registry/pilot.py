"""Freeze and verify small, authorized real-source pilot selections."""

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path, PurePosixPath

from app.registry.catalog import APPROVED_FOR_INTERNAL_RESEARCH, SourceRegistryEntry


class PilotSelectionError(ValueError):
    """Raised when a pilot selection is not reproducible or authorized."""


@dataclass(frozen=True)
class PilotRecord:
    nct_id: str
    registry_identifier: str
    local_path: str
    source_url: str
    upstream_last_updated: str
    sha256: str


@dataclass(frozen=True)
class PilotSelection:
    name: str
    version: str
    scope: str
    not_for_clinical_validation: bool
    records: tuple[PilotRecord, ...]


def _require_string(payload: dict[str, object], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise PilotSelectionError(f"Pilot field '{field}' must be a non-empty string.")
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source_file:
        while block := source_file.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def _parse_relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise PilotSelectionError("local_path must be a relative path inside source/_registry.")
    return path.as_posix()


def _record_from_payload(payload: object, registry_entries: dict[str, SourceRegistryEntry]) -> PilotRecord:
    if not isinstance(payload, dict):
        raise PilotSelectionError("Every pilot record must be an object.")
    registry_identifier = _require_string(payload, "registry_identifier")
    registry_entry = registry_entries.get(registry_identifier)
    if registry_entry is None:
        raise PilotSelectionError("Every pilot record must reference a registered source.")
    if (
        registry_entry.approval_status != APPROVED_FOR_INTERNAL_RESEARCH
        or not registry_entry.pilot_candidate
        or not {"ingest", "index", "display_excerpt"}.issubset(registry_entry.allowed_uses)
    ):
        raise PilotSelectionError("Pilot records require an approved source with explicit ingest, index, and display permission.")
    nct_id = _require_string(payload, "nct_id")
    if len(nct_id) != 11 or not nct_id.startswith("NCT") or not nct_id[3:].isdigit():
        raise PilotSelectionError("nct_id must use the ClinicalTrials.gov NCT######## format.")
    source_url = _require_string(payload, "source_url")
    if source_url != f"https://clinicaltrials.gov/study/{nct_id}":
        raise PilotSelectionError("source_url must be the canonical ClinicalTrials.gov study URL for nct_id.")
    sha256 = _require_string(payload, "sha256").lower()
    if len(sha256) != 64 or any(character not in "0123456789abcdef" for character in sha256):
        raise PilotSelectionError("sha256 must be a lowercase 64-character hexadecimal digest.")
    return PilotRecord(
        nct_id=nct_id,
        registry_identifier=registry_identifier,
        local_path=_parse_relative_path(_require_string(payload, "local_path")),
        source_url=source_url,
        upstream_last_updated=_require_string(payload, "upstream_last_updated"),
        sha256=sha256,
    )


def load_pilot_selection(
    path: Path,
    registry_entries: tuple[SourceRegistryEntry, ...],
    registry_root: Path,
) -> PilotSelection:
    """Load a bounded selection and verify each local source checksum."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise PilotSelectionError(f"Unable to read pilot selection: {path}") from error
    except json.JSONDecodeError as error:
        raise PilotSelectionError(f"Pilot selection is not valid JSON: {path}") from error
    if not isinstance(payload, dict):
        raise PilotSelectionError("Pilot selection root must be an object.")
    if payload.get("not_for_clinical_validation") is not True:
        raise PilotSelectionError("Real-source pilots must explicitly forbid clinical validation use.")
    records_payload = payload.get("records")
    if not isinstance(records_payload, list) or not 5 <= len(records_payload) <= 10:
        raise PilotSelectionError("Pilot selection must contain between five and ten records.")
    registry_by_identifier = {entry.identifier: entry for entry in registry_entries}
    records = tuple(_record_from_payload(record, registry_by_identifier) for record in records_payload)
    if len({record.nct_id for record in records}) != len(records):
        raise PilotSelectionError("Pilot NCT identifiers must be unique.")
    if len({record.local_path for record in records}) != len(records):
        raise PilotSelectionError("Pilot local paths must be unique.")
    root = registry_root.resolve()
    for record in records:
        source_path = (root / record.local_path).resolve()
        try:
            source_path.relative_to(root)
        except ValueError as error:
            raise PilotSelectionError("Pilot local_path must remain within source/_registry.") from error
        if not source_path.is_file():
            raise PilotSelectionError(f"Pilot source file does not exist: {record.local_path}")
        if _sha256(source_path) != record.sha256:
            raise PilotSelectionError(f"Pilot source checksum does not match: {record.local_path}")
    return PilotSelection(
        name=_require_string(payload, "name"),
        version=_require_string(payload, "version"),
        scope=_require_string(payload, "scope"),
        not_for_clinical_validation=True,
        records=records,
    )
