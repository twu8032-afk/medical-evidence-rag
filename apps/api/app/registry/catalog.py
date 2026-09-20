"""Validate auditable local-source registry manifests before ingestion."""

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path, PurePosixPath


API_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_ROOT = API_ROOT.parents[1] if API_ROOT.parent.name == "apps" else API_ROOT
REGISTRY_ROOT = REPOSITORY_ROOT / "source" / "_registry"
APPROVED_FOR_INTERNAL_RESEARCH = "approved_for_internal_research"
PENDING_LICENSE_REVIEW = "pending_license_review"
NOT_APPROVED = "not_approved"
APPROVAL_STATUSES = {
    APPROVED_FOR_INTERNAL_RESEARCH,
    PENDING_LICENSE_REVIEW,
    NOT_APPROVED,
}
ALLOWED_USES = {"ingest", "index", "display_excerpt", "redistribute"}


class SourceRegistryError(ValueError):
    """Raised when a source registry entry violates a safety boundary."""


@dataclass(frozen=True)
class SourceRegistryEntry:
    identifier: str
    source_system: str
    local_path: str
    source_url: str
    retrieved_on: date
    snapshot_version: str
    integrity_strategy: str
    content_format: str
    candidate_document_type: str
    approval_status: str
    allowed_uses: frozenset[str]
    rights_basis_url: str
    review_status: str
    review_notes: str
    direct_bulk_ingestion_prohibited: bool
    pilot_candidate: bool


def _require_string(payload: dict[str, object], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise SourceRegistryError(f"Registry field '{field}' must be a non-empty string.")
    return value


def _parse_local_path(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise SourceRegistryError("local_path must be a non-empty relative path inside source/_registry.")
    return path.as_posix()


def _validate_uses(payload: dict[str, object]) -> frozenset[str]:
    uses = payload.get("allowed_uses")
    if not isinstance(uses, list) or not all(isinstance(use, str) for use in uses):
        raise SourceRegistryError("allowed_uses must be a list of strings.")
    unknown_uses = set(uses) - ALLOWED_USES
    if unknown_uses:
        raise SourceRegistryError(f"allowed_uses contains unsupported values: {sorted(unknown_uses)}.")
    return frozenset(uses)


def _entry_from_payload(payload: object) -> SourceRegistryEntry:
    if not isinstance(payload, dict):
        raise SourceRegistryError("Every source registry entry must be an object.")
    approval_status = _require_string(payload, "approval_status")
    if approval_status not in APPROVAL_STATUSES:
        raise SourceRegistryError("approval_status is unsupported.")
    allowed_uses = _validate_uses(payload)
    direct_bulk_ingestion_prohibited = payload.get("direct_bulk_ingestion_prohibited")
    pilot_candidate = payload.get("pilot_candidate")
    if not isinstance(direct_bulk_ingestion_prohibited, bool) or not isinstance(pilot_candidate, bool):
        raise SourceRegistryError("direct_bulk_ingestion_prohibited and pilot_candidate must be booleans.")
    if approval_status != APPROVED_FOR_INTERNAL_RESEARCH and allowed_uses & {"ingest", "index", "display_excerpt"}:
        raise SourceRegistryError("Unapproved or pending sources may not be marked for ingestion, indexing, or display.")
    if approval_status != APPROVED_FOR_INTERNAL_RESEARCH and allowed_uses:
        raise SourceRegistryError("Unapproved or pending sources may not have allowed uses.")
    if approval_status == PENDING_LICENSE_REVIEW and pilot_candidate:
        raise SourceRegistryError("Pending-license sources cannot be pilot candidates.")
    if approval_status == APPROVED_FOR_INTERNAL_RESEARCH and not _require_string(payload, "rights_basis_url"):
        raise SourceRegistryError("Approved sources require a rights_basis_url.")
    if payload.get("source_system") == "pmc" and approval_status == APPROVED_FOR_INTERNAL_RESEARCH:
        raise SourceRegistryError("PMC entries require article-level license review before approval.")
    if payload.get("source_system") == "openfda" and not direct_bulk_ingestion_prohibited:
        raise SourceRegistryError("OpenFDA snapshots must prohibit direct bulk ingestion.")

    try:
        retrieved_on = date.fromisoformat(_require_string(payload, "retrieved_on"))
    except ValueError as error:
        raise SourceRegistryError("retrieved_on must use ISO date format YYYY-MM-DD.") from error
    return SourceRegistryEntry(
        identifier=_require_string(payload, "identifier"),
        source_system=_require_string(payload, "source_system"),
        local_path=_parse_local_path(_require_string(payload, "local_path")),
        source_url=_require_string(payload, "source_url"),
        retrieved_on=retrieved_on,
        snapshot_version=_require_string(payload, "snapshot_version"),
        integrity_strategy=_require_string(payload, "integrity_strategy"),
        content_format=_require_string(payload, "content_format"),
        candidate_document_type=_require_string(payload, "candidate_document_type"),
        approval_status=approval_status,
        allowed_uses=allowed_uses,
        rights_basis_url=_require_string(payload, "rights_basis_url"),
        review_status=_require_string(payload, "review_status"),
        review_notes=_require_string(payload, "review_notes"),
        direct_bulk_ingestion_prohibited=direct_bulk_ingestion_prohibited,
        pilot_candidate=pilot_candidate,
    )


def load_source_registry(path: Path, registry_root: Path = REGISTRY_ROOT) -> tuple[SourceRegistryEntry, ...]:
    """Load a versioned source registry without opening source documents."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise SourceRegistryError(f"Unable to read source registry: {path}") from error
    except json.JSONDecodeError as error:
        raise SourceRegistryError(f"Source registry is not valid JSON: {path}") from error
    if not isinstance(payload, dict):
        raise SourceRegistryError("Source registry root must be an object.")
    entries_payload = payload.get("entries")
    if not isinstance(entries_payload, list) or not entries_payload:
        raise SourceRegistryError("Source registry must contain at least one entry.")
    entries = tuple(_entry_from_payload(entry) for entry in entries_payload)
    identifiers = [entry.identifier for entry in entries]
    if len(set(identifiers)) != len(identifiers):
        raise SourceRegistryError("Source registry identifiers must be unique.")
    for entry in entries:
        resolved_path = (registry_root / entry.local_path).resolve()
        try:
            resolved_path.relative_to(registry_root.resolve())
        except ValueError as error:
            raise SourceRegistryError("local_path must remain within source/_registry.") from error
        if not resolved_path.exists():
            raise SourceRegistryError(f"Registered local_path does not exist: {entry.local_path}")
    return entries
