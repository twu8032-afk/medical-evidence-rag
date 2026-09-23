"""Run a database-free canonicalization preflight for pending OpenFDA selections."""

from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
from typing import Any

from app.ingestion.openfda import canonical_content_sha256, chunk_openfda_label, parse_cleaned_openfda_record


class OpenFdaPreflightError(ValueError):
    """Raised when a pending OpenFDA selection cannot be reproduced safely."""


PROVENANCE_FIELDS = (
    "source_file",
    "source_record_number",
    "id",
    "set_id",
    "version",
    "effective_time",
    "content_sha256",
    "source_sha256",
    "cleaner_version",
)


def _read_json(path: Path, description: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise OpenFdaPreflightError(f"Unable to read {description}: {path}") from error
    except json.JSONDecodeError as error:
        raise OpenFdaPreflightError(f"Invalid JSON in {description}: {path}") from error
    if not isinstance(payload, dict):
        raise OpenFdaPreflightError(f"{description.capitalize()} must be a JSON object.")
    return payload


def _selected_records(draft: dict[str, Any]) -> list[dict[str, Any]]:
    if draft.get("not_for_clinical_validation") is not True:
        raise OpenFdaPreflightError("Selection draft must forbid clinical validation use.")
    if draft.get("ingestion_permitted") is not False:
        raise OpenFdaPreflightError("Preflight only accepts a non-authorized selection draft.")
    records = draft.get("records")
    if not isinstance(records, list):
        raise OpenFdaPreflightError("Selection draft must contain a records list.")
    selected = [record for record in records if isinstance(record, dict) and record.get("selection_status") == "selected_pending_authorization"]
    if not 3 <= len(selected) <= 5:
        raise OpenFdaPreflightError("Selection draft must contain between three and five pending selected records.")
    keys = {(record.get("source_file"), record.get("source_record_number")) for record in selected}
    if len(keys) != len(selected):
        raise OpenFdaPreflightError("Selection draft contains duplicate selected source records.")
    return selected


def _source_record(path: Path, record_number: int) -> dict[str, Any]:
    if not isinstance(record_number, int) or record_number < 1:
        raise OpenFdaPreflightError("Selected source_record_number must be a positive integer.")
    try:
        with path.open("rb") as source:
            for line in source:
                payload = json.loads(line)
                if isinstance(payload, dict) and payload.get("source_record_number") == record_number:
                    return payload
    except OSError as error:
        raise OpenFdaPreflightError(f"Unable to read cleaned NDJSON file: {path}") from error
    except json.JSONDecodeError as error:
        raise OpenFdaPreflightError(f"Cleaned NDJSON has invalid JSON: {path}") from error
    raise OpenFdaPreflightError(f"source_record_number {record_number} was not found in {path}.")


def _title_source(payload: dict[str, Any]) -> str:
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        return "fallback"
    openfda = metadata.get("openfda")
    if not isinstance(openfda, dict):
        return "fallback"
    for field in ("brand_name", "generic_name", "substance_name"):
        value = openfda.get(field)
        if isinstance(value, list) and any(isinstance(item, str) and item.strip() for item in value):
            return f"metadata.openfda.{field}"
    return "fallback"


def _validate_provenance(selected: dict[str, Any], payload: dict[str, Any]) -> None:
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        raise OpenFdaPreflightError("Selected cleaned record lacks metadata.")
    actual = {
        "source_record_number": payload.get("source_record_number"),
        "id": metadata.get("id"),
        "set_id": metadata.get("set_id"),
        "version": metadata.get("version"),
        "effective_time": metadata.get("effective_time"),
        "content_sha256": payload.get("content_sha256"),
    }
    for field in ("source_record_number", "id", "set_id", "version", "effective_time", "content_sha256"):
        if selected.get(field) != actual[field]:
            raise OpenFdaPreflightError(f"Selected provenance does not match cleaned record for field '{field}'.")
    if any(selected.get(field) in (None, "") for field in PROVENANCE_FIELDS):
        raise OpenFdaPreflightError("Selected record has incomplete provenance.")


def run_openfda_preflight(selection_draft: Path, project_root: Path) -> dict[str, Any]:
    """Validate and canonicalize selected records without any database or model call."""
    draft = _read_json(selection_draft, "selection draft")
    records = _selected_records(draft)
    results: list[dict[str, Any]] = []
    for selected in records:
        source_file = selected.get("source_file")
        if not isinstance(source_file, str) or not source_file:
            raise OpenFdaPreflightError("Selected record requires a project-relative source_file.")
        source_path = (project_root / source_file).resolve()
        try:
            source_path.relative_to(project_root.resolve())
        except ValueError as error:
            raise OpenFdaPreflightError("Selected source_file must remain inside the project root.") from error
        payload = _source_record(source_path, selected.get("source_record_number"))
        _validate_provenance(selected, payload)
        label = parse_cleaned_openfda_record(payload)
        chunks = chunk_openfda_label(label)
        table_blocks = sum(
            1
            for section in label.sections
            for block in section.blocks
            if block.content_type == "table"
        )
        results.append(
            {
                "candidate_key": selected["candidate_key"],
                "provenance": {field: selected[field] for field in PROVENANCE_FIELDS},
                "cleaner_version_validation": "source-level provenance retained from the reviewed selection draft",
                "title": label.title,
                "title_source": _title_source(payload),
                "section_count": len(label.sections),
                "section_paths": [list(section.section_path) for section in label.sections],
                "table_block_count": table_blocks,
                "chunk_count": len(chunks),
                "canonical_content_sha256": canonical_content_sha256(label),
            }
        )
    return {
        "report_type": "openfda-canonicalization-preflight",
        "authorization_status": "pending_license_review",
        "database_accessed": False,
        "embedding_called": False,
        "selection_draft_sha256": sha256(selection_draft.read_bytes()).hexdigest(),
        "records": results,
    }
