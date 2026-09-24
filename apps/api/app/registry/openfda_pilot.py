"""Validate a bounded, explicitly authorized OpenFDA controlled pilot."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
from typing import Any

from app.registry.catalog import APPROVED_FOR_INTERNAL_RESEARCH, SourceRegistryEntry


OPENFDA_REGISTRY_IDENTIFIER = "openfda-drug-label-snapshot-2026-09-20"
REQUIRED_USES = frozenset({"ingest", "index", "display_excerpt"})
REQUIRED_PROHIBITED_USES = frozenset(
    {"embedding", "external_model_transmission", "redistribute", "clinical_validation", "direct_bulk_ingestion"}
)


class OpenFdaPilotAuthorizationError(ValueError):
    """Raised when an OpenFDA pilot import lacks an explicit authorization boundary."""


@dataclass(frozen=True)
class OpenFdaPilotRecord:
    source_file: str
    source_record_number: int
    label_id: str
    set_id: str
    version: str
    effective_time: str
    content_sha256: str
    source_sha256: str
    cleaner_version: str


@dataclass(frozen=True)
class OpenFdaAuthorizedPilot:
    registry_identifier: str
    manifest_sha256: str
    license_notice: str
    records: tuple[OpenFdaPilotRecord, ...]


@dataclass(frozen=True)
class OpenFdaEmbeddingAuthorization:
    manifest_sha256: str
    records: tuple[OpenFdaPilotRecord, ...]
    provider: str
    api_base_url: str
    model: str
    dimensions: int
    max_embedding_chunks: int
    max_embedding_requests: int
    max_retry_per_request: int
    cost_budget_usd: float
    hard_stop_on_budget_exceeded: bool


def _require_string(payload: dict[str, object], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise OpenFdaPilotAuthorizationError(f"OpenFDA pilot field '{field}' must be a non-empty string.")
    return value


def _require_sha256(value: object, field: str) -> str:
    result = _require_string({field: value}, field).lower()
    if len(result) != 64 or any(character not in "0123456789abcdef" for character in result):
        raise OpenFdaPilotAuthorizationError(f"OpenFDA pilot field '{field}' must be a lowercase SHA-256 digest.")
    return result


def _relative_path(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise OpenFdaPilotAuthorizationError("OpenFDA source_file must be a non-empty project-relative path.")
    return path.as_posix()


def _record_from_payload(payload: object) -> OpenFdaPilotRecord:
    if not isinstance(payload, dict):
        raise OpenFdaPilotAuthorizationError("Every OpenFDA pilot record must be an object.")
    record_number = payload.get("source_record_number")
    if not isinstance(record_number, int) or record_number < 1:
        raise OpenFdaPilotAuthorizationError("OpenFDA source_record_number must be a positive integer.")
    return OpenFdaPilotRecord(
        source_file=_relative_path(_require_string(payload, "source_file")),
        source_record_number=record_number,
        label_id=_require_string(payload, "id"),
        set_id=_require_string(payload, "set_id"),
        version=_require_string(payload, "version"),
        effective_time=_require_string(payload, "effective_time"),
        content_sha256=_require_sha256(payload.get("content_sha256"), "content_sha256"),
        source_sha256=_require_sha256(payload.get("source_sha256"), "source_sha256"),
        cleaner_version=_require_string(payload, "cleaner_version"),
    )


def _authorized_registry_entry(registry_entries: tuple[SourceRegistryEntry, ...]) -> SourceRegistryEntry:
    entry = next((item for item in registry_entries if item.identifier == OPENFDA_REGISTRY_IDENTIFIER), None)
    if entry is None:
        raise OpenFdaPilotAuthorizationError("OpenFDA source registry entry is missing.")
    if entry.source_system != "openfda":
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot must reference the OpenFDA source registry entry.")
    if entry.approval_status != APPROVED_FOR_INTERNAL_RESEARCH:
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot requires registry approval for internal research.")
    if not entry.pilot_candidate or not REQUIRED_USES.issubset(entry.allowed_uses):
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot requires explicit ingest, index, and display_excerpt authorization.")
    if not entry.direct_bulk_ingestion_prohibited:
        raise OpenFdaPilotAuthorizationError("OpenFDA controlled pilots must keep direct bulk ingestion prohibited.")
    return entry


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise OpenFdaPilotAuthorizationError(f"Unable to read OpenFDA pilot manifest: {path}") from error
    except json.JSONDecodeError as error:
        raise OpenFdaPilotAuthorizationError(f"OpenFDA pilot manifest is not valid JSON: {path}") from error
    if not isinstance(payload, dict):
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest root must be an object.")
    return payload


def _project_file(project_root: Path, value: object, field: str) -> Path:
    relative_path = _relative_path(_require_string({field: value}, field))
    resolved_path = (project_root / relative_path).resolve()
    try:
        resolved_path.relative_to(project_root.resolve())
    except ValueError as error:
        raise OpenFdaPilotAuthorizationError(f"OpenFDA pilot field '{field}' must remain inside the project root.") from error
    if not resolved_path.is_file():
        raise OpenFdaPilotAuthorizationError(f"OpenFDA pilot file is unavailable: {relative_path}")
    return resolved_path


def load_openfda_authorized_pilot(
    path: Path,
    registry_entries: tuple[SourceRegistryEntry, ...],
    registry_manifest_path: Path,
    project_root: Path,
) -> OpenFdaAuthorizedPilot:
    """Load a 3-5 record manifest after the registry has been explicitly approved."""
    payload = _read_manifest(path)
    if payload.get("not_for_clinical_validation") is not True:
        raise OpenFdaPilotAuthorizationError("OpenFDA pilots must explicitly forbid clinical validation use.")
    if payload.get("authorization_status") != "authorized_for_controlled_pilot":
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest is not authorized for controlled ingestion.")
    if payload.get("ingestion_permitted") is not True:
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest does not permit ingestion.")
    authorized_uses = payload.get("authorized_uses")
    if not isinstance(authorized_uses, list) or frozenset(authorized_uses) != REQUIRED_USES:
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest must authorize only ingest, index, and display_excerpt.")
    prohibited_uses = payload.get("prohibited_uses")
    if not isinstance(prohibited_uses, list) or not REQUIRED_PROHIBITED_USES.issubset(prohibited_uses):
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest must explicitly prohibit embedding and out-of-scope uses.")
    source_snapshot = payload.get("source_snapshot")
    if not isinstance(source_snapshot, dict):
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest requires a source_snapshot object.")
    registry = _authorized_registry_entry(registry_entries)
    if source_snapshot.get("registry_identifier") != registry.identifier:
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest registry identifier does not match the registry.")
    expected_registry_sha256 = sha256(registry_manifest_path.read_bytes()).hexdigest()
    if source_snapshot.get("registry_sha256") != expected_registry_sha256:
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest is not pinned to the current source registry revision.")
    for path_field, hash_field in (
        ("candidate_pool", "candidate_pool_sha256"),
        ("selection_draft", "selection_draft_sha256"),
    ):
        artifact_path = _project_file(project_root, source_snapshot.get(path_field), path_field)
        expected_hash = _require_sha256(source_snapshot.get(hash_field), hash_field)
        if sha256(artifact_path.read_bytes()).hexdigest() != expected_hash:
            raise OpenFdaPilotAuthorizationError(f"OpenFDA pilot manifest is not pinned to the current {path_field} revision.")
    records_payload = payload.get("records")
    if not isinstance(records_payload, list) or not 3 <= len(records_payload) <= 5:
        raise OpenFdaPilotAuthorizationError("OpenFDA authorized pilot must contain between three and five records.")
    records = tuple(_record_from_payload(item) for item in records_payload)
    keys = {(record.source_file, record.source_record_number) for record in records}
    if len(keys) != len(records):
        raise OpenFdaPilotAuthorizationError("OpenFDA pilot manifest contains duplicate source_file/source_record_number records.")
    return OpenFdaAuthorizedPilot(
        registry_identifier=registry.identifier,
        manifest_sha256=sha256(path.read_bytes()).hexdigest(),
        license_notice=_require_string(payload, "license_notice"),
        records=records,
    )


def load_openfda_embedding_authorization(
    path: Path,
    registry_entries: tuple[SourceRegistryEntry, ...],
    registry_manifest_path: Path,
    project_root: Path,
) -> OpenFdaEmbeddingAuthorization:
    """Load the separate, bounded embedding gate from an authorized pilot."""
    pilot = load_openfda_authorized_pilot(path, registry_entries, registry_manifest_path, project_root)
    payload = _read_manifest(path)
    authorization = payload.get("embedding_authorization")
    if not isinstance(authorization, dict) or authorization.get("status") != "authorized_for_controlled_pilot":
        raise OpenFdaPilotAuthorizationError("OpenFDA embedding authorization is missing or not authorized.")
    scope = authorization.get("scope")
    if not isinstance(scope, dict) or scope.get("record_count") != 5 or scope.get("chunk_count") != 264:
        raise OpenFdaPilotAuthorizationError("OpenFDA embedding authorization must be bounded to five records and 264 chunks.")
    if scope.get("records") != "only the five records in this manifest":
        raise OpenFdaPilotAuthorizationError("OpenFDA embedding authorization must cover only manifest records.")

    def required_text(field: str) -> str:
        value = authorization.get(field)
        if not isinstance(value, str) or not value.strip():
            raise OpenFdaPilotAuthorizationError(f"OpenFDA embedding authorization field '{field}' is required.")
        return value

    dimensions = authorization.get("dimensions")
    limits = authorization.get("limits")
    if not isinstance(dimensions, int) or dimensions != 4096 or not isinstance(limits, dict):
        raise OpenFdaPilotAuthorizationError("OpenFDA embedding authorization requires 4096 dimensions and limits.")
    limit_fields = ("max_embedding_chunks", "max_embedding_requests", "max_retry_per_request")
    if any(not isinstance(limits.get(field), int) or limits[field] < 0 for field in limit_fields):
        raise OpenFdaPilotAuthorizationError("OpenFDA embedding authorization limits must be non-negative integers.")
    cost_budget = limits.get("cost_budget_usd")
    if not isinstance(cost_budget, (int, float)) or cost_budget <= 0:
        raise OpenFdaPilotAuthorizationError("OpenFDA embedding authorization requires a positive cost budget.")
    if limits.get("hard_stop_on_budget_exceeded") is not True:
        raise OpenFdaPilotAuthorizationError("OpenFDA embedding authorization must enforce a hard budget stop.")
    return OpenFdaEmbeddingAuthorization(
        manifest_sha256=pilot.manifest_sha256,
        records=pilot.records,
        provider=required_text("provider"),
        api_base_url=required_text("api_base_url"),
        model=required_text("model"),
        dimensions=dimensions,
        max_embedding_chunks=limits["max_embedding_chunks"],
        max_embedding_requests=limits["max_embedding_requests"],
        max_retry_per_request=limits["max_retry_per_request"],
        cost_budget_usd=float(cost_budget),
        hard_stop_on_budget_exceeded=True,
    )


def authorize_openfda_record(
    pilot: OpenFdaAuthorizedPilot,
    project_root: Path,
    input_path: Path,
    record_number: int,
    source_bytes: bytes,
) -> OpenFdaPilotRecord:
    """Verify that one exact NDJSON line is covered by the frozen authorized pilot."""
    try:
        relative_input = input_path.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError as error:
        raise OpenFdaPilotAuthorizationError("OpenFDA input must remain inside the project root.") from error
    record = next(
        (
            item
            for item in pilot.records
            if item.source_file == relative_input and item.source_record_number == record_number
        ),
        None,
    )
    if record is None:
        raise OpenFdaPilotAuthorizationError("The requested OpenFDA record is not in the authorized controlled pilot.")
    try:
        payload = json.loads(source_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise OpenFdaPilotAuthorizationError("Selected OpenFDA source record must be valid UTF-8 JSON.") from error
    if not isinstance(payload, dict):
        raise OpenFdaPilotAuthorizationError("Selected OpenFDA source record must be a JSON object.")
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        raise OpenFdaPilotAuthorizationError("Selected OpenFDA source record lacks metadata.")
    actual = {
        "source_record_number": payload.get("source_record_number"),
        "id": metadata.get("id"),
        "set_id": metadata.get("set_id"),
        "version": metadata.get("version"),
        "effective_time": metadata.get("effective_time"),
        "content_sha256": payload.get("content_sha256"),
    }
    expected = {
        "source_record_number": record.source_record_number,
        "id": record.label_id,
        "set_id": record.set_id,
        "version": record.version,
        "effective_time": record.effective_time,
        "content_sha256": record.content_sha256,
    }
    if actual != expected:
        raise OpenFdaPilotAuthorizationError("Selected OpenFDA source record does not match its authorized provenance.")
    return record
