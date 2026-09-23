"""Create a non-runnable OpenFDA pilot selection draft from reviewed candidates."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from review_openfda import CandidatePoolEntry, read_candidate_pool, review_filename


OPENFDA_REGISTRY_IDENTIFIER = "openfda-drug-label-snapshot-2026-09-20"
PENDING_LICENSE_REVIEW = "pending_license_review"


def _read_json(path: Path, description: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as error:
        raise ValueError(f"Unable to read {description}: {path}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON in {description}: {path}") from error
    if not isinstance(payload, dict):
        raise ValueError(f"{description.capitalize()} must be a JSON object: {path}")
    return payload


def openfda_registry_entry(registry_path: Path) -> dict[str, Any]:
    """Locate the registered source and preserve its current non-authorized state."""
    registry = _read_json(registry_path, "source registry")
    entries = registry.get("entries")
    if not isinstance(entries, list):
        raise ValueError("Source registry requires an entries list.")
    for entry in entries:
        if isinstance(entry, dict) and entry.get("identifier") == OPENFDA_REGISTRY_IDENTIFIER:
            if entry.get("approval_status") != PENDING_LICENSE_REVIEW:
                raise ValueError(
                    "OpenFDA selection drafts are only for a pending license review; "
                    "use the authorized pilot workflow after approval."
                )
            if entry.get("allowed_uses") != []:
                raise ValueError("Pending OpenFDA source must not have allowed uses in the registry.")
            return entry
    raise ValueError(f"OpenFDA registry entry was not found: {OPENFDA_REGISTRY_IDENTIFIER}")


def _review_provenance(review_path: Path) -> dict[str, str]:
    """Read only the rendered Source section needed to bind a review to a candidate."""
    try:
        text = review_path.read_text(encoding="utf-8")
    except OSError as error:
        raise ValueError(f"Missing review file for candidate: {review_path}") from error
    values: dict[str, str] = {}
    for line in text.splitlines():
        if not line.startswith("- ") or ": " not in line:
            continue
        key, value = line[2:].split(": ", maxsplit=1)
        if key in {"source_file", "source_record_number", "id", "set_id", "version", "effective_time", "content_sha256", "source_sha256", "cleaner_version"}:
            values[key] = value
    required = {"source_file", "source_record_number", "id", "set_id", "version", "effective_time", "content_sha256", "source_sha256", "cleaner_version"}
    missing = required.difference(values)
    if missing:
        raise ValueError(f"Review file lacks required provenance ({', '.join(sorted(missing))}): {review_path}")
    return values


def _selection_record(entry: CandidatePoolEntry, review_path: Path) -> dict[str, object]:
    provenance = _review_provenance(review_path)
    expected = {
        "source_file": entry.source_file,
        "source_record_number": str(entry.source_record_number),
        "id": entry.label_id,
        "set_id": entry.set_id,
        "version": entry.version,
        "effective_time": entry.effective_time,
        "source_sha256": entry.source_sha256,
        "cleaner_version": entry.cleaner_version,
    }
    for field, expected_value in expected.items():
        if provenance[field] != expected_value:
            raise ValueError(
                f"Review provenance mismatch for {entry.source_file}#{entry.source_record_number}: "
                f"{field} is {provenance[field]!r}, expected {expected_value!r}."
            )
    return {
        "candidate_key": f"{entry.source_file}#{entry.source_record_number}",
        "title": entry.title,
        "source_file": entry.source_file,
        "source_record_number": entry.source_record_number,
        "review_file": review_path.as_posix(),
        "id": entry.label_id,
        "set_id": entry.set_id,
        "version": entry.version,
        "effective_time": entry.effective_time,
        "content_sha256": provenance["content_sha256"],
        "source_sha256": entry.source_sha256,
        "cleaner_version": entry.cleaner_version,
        "signal_fields": list(entry.signal_fields),
        "has_html_table": entry.has_html_table,
        "selection_status": "pending_human_selection",
        "selection_rationale": "",
        "terms_and_use_review": "pending",
        "requested_uses": [],
        "requested_uses_status": "not_requested",
        "reviewer": "",
        "reviewed_on": "",
    }


def build_selection_draft(
    candidate_pool: Path,
    review_dir: Path,
    registry_path: Path,
    project_root: Path | None = None,
) -> dict[str, object]:
    """Build a bounded human-selection draft without granting any data-use permission."""
    root = (project_root or Path.cwd()).resolve()
    registry_entry = openfda_registry_entry(registry_path)
    entries = read_candidate_pool(candidate_pool, project_root=root)
    records = []
    for entry in entries:
        review_path = review_dir / review_filename(entry)
        records.append(_selection_record(entry, review_path))
    return {
        "name": "openfda-controlled-pilot-selection",
        "version": "v1-draft",
        "scope": "pending-authorization-human-selection-draft",
        "draft_status": "requires_human_selection_and_license_review",
        "not_for_clinical_validation": True,
        "ingestion_permitted": False,
        "source_snapshot": {
            "registry_identifier": OPENFDA_REGISTRY_IDENTIFIER,
            "registry_sha256": hashlib.sha256(registry_path.read_bytes()).hexdigest(),
            "registry_approval_status": registry_entry["approval_status"],
            "candidate_pool": candidate_pool.as_posix(),
            "candidate_pool_sha256": hashlib.sha256(candidate_pool.read_bytes()).hexdigest(),
            "review_directory": review_dir.as_posix(),
        },
        "selection_requirements": {
            "target_selected_record_count": "3_to_5",
            "required_before_authorized_pilot": [
                "Every selected record has a non-empty selection_rationale.",
                "Every selected record has a completed terms_and_use_review.",
                "Every selected record explicitly records requested uses as pending internal authorization, not as approved uses.",
                "An independent reviewer and review date are recorded.",
                "The source registry is separately updated and approved before any import, index, or excerpt display.",
            ],
        },
        "records": records,
    }


def write_draft(output: Path, draft: dict[str, object]) -> None:
    """Atomically write only to an explicit, previously absent draft path."""
    if output.exists():
        raise ValueError(f"Selection draft already exists and will not be overwritten: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=output.parent, suffix=".tmp") as temporary:
            temporary_path = Path(temporary.name)
            json.dump(draft, temporary, ensure_ascii=False, indent=2)
            temporary.write("\n")
            temporary.flush()
        assert temporary_path is not None
        temporary_path.replace(output)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create a non-runnable OpenFDA controlled-pilot selection draft.")
    parser.add_argument("--candidate-pool", required=True, type=Path, help="Reviewed OpenFDA candidate JSONL.")
    parser.add_argument("--review-dir", required=True, type=Path, help="Directory containing the corresponding review Markdown files.")
    parser.add_argument("--registry", type=Path, default=Path("docs/source-registry.json"), help="Source registry JSON.")
    parser.add_argument("--output", required=True, type=Path, help="New draft JSON path; existing files are never overwritten.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        draft = build_selection_draft(args.candidate_pool, args.review_dir, args.registry)
        write_draft(args.output, draft)
    except (OSError, ValueError) as error:
        print(f"OpenFDA selection draft failed: {error}")
        return 1
    print(f"Wrote pending-authorization selection draft with {len(draft['records'])} candidate(s) to {args.output}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
