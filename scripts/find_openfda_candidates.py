"""Find traceable OpenFDA pilot candidates without modifying cleaned NDJSON."""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any


HTML_TABLE = re.compile(r"<\s*table\b", re.IGNORECASE)
SIGNAL_FIELDS = (
    "boxed_warning",
    "dosage_and_administration",
    "contraindications",
    "adverse_reactions",
    "adverse_reactions_table",
    "drug_interactions",
    "pregnancy",
    "nursing",
    "pediatric_use",
    "geriatric_use",
)


@dataclass(frozen=True)
class OpenFdaCandidate:
    """The compact, reproducible facts needed to choose a pilot label."""

    source_record_number: int
    title: str
    label_id: str
    set_id: str
    version: str
    effective_time: str
    signal_fields: tuple[str, ...]
    html_source_field_count: int
    has_html_table: bool


@dataclass(frozen=True)
class SourceProvenance:
    """The report-backed facts required to audit a selected candidate."""

    source_file: str
    source_report: str
    source_archive: str
    source_sha256: str
    cleaner_version: str


def _first_string(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return ""


def _title(metadata: dict[str, Any]) -> str:
    openfda = metadata.get("openfda")
    if isinstance(openfda, dict):
        for field in ("brand_name", "generic_name", "substance_name"):
            if title := _first_string(openfda.get(field)):
                return title
    return "OpenFDA drug label"


def candidate_from_payload(payload: object) -> OpenFdaCandidate | None:
    """Extract one candidate summary, ignoring malformed cleaned NDJSON objects."""
    if not isinstance(payload, dict):
        return None
    source_record_number = payload.get("source_record_number")
    retrieval_fields = payload.get("retrieval_fields")
    metadata = payload.get("metadata")
    html_source_fields = payload.get("html_source_fields", {})
    if (
        not isinstance(source_record_number, int)
        or source_record_number < 1
        or not isinstance(retrieval_fields, dict)
        or not isinstance(metadata, dict)
        or not isinstance(html_source_fields, dict)
    ):
        return None

    html_values = [value for value in html_source_fields.values() if isinstance(value, str)]
    return OpenFdaCandidate(
        source_record_number=source_record_number,
        title=_title(metadata),
        label_id=_first_string(metadata.get("id")),
        set_id=_first_string(metadata.get("set_id")),
        version=_first_string(metadata.get("version")),
        effective_time=_first_string(metadata.get("effective_time")),
        signal_fields=tuple(field for field in SIGNAL_FIELDS if field in retrieval_fields),
        html_source_field_count=len(html_values),
        has_html_table=any(HTML_TABLE.search(value) for value in html_values),
    )


def iter_candidates(source: Path) -> Iterator[OpenFdaCandidate]:
    """Stream candidate summaries from an NDJSON file without loading it into memory."""
    try:
        with source.open("r", encoding="utf-8") as cleaned_file:
            for line_number, line in enumerate(cleaned_file, start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSON on NDJSON line {line_number}.") from error
                candidate = candidate_from_payload(payload)
                if candidate is None:
                    raise ValueError(f"NDJSON line {line_number} is not a valid cleaned OpenFDA record.")
                yield candidate
    except OSError as error:
        raise ValueError(f"Unable to read NDJSON file: {source}") from error


def select_candidates(
    source: Path,
    required_fields: frozenset[str],
    require_html_table: bool,
    limit: int,
) -> Iterator[OpenFdaCandidate]:
    """Yield matching candidate summaries in source-record order."""
    if limit < 1:
        raise ValueError("limit must be positive.")
    unknown_fields = required_fields.difference(SIGNAL_FIELDS)
    if unknown_fields:
        allowed = ", ".join(SIGNAL_FIELDS)
        invalid = ", ".join(sorted(unknown_fields))
        raise ValueError(f"Unknown required field(s): {invalid}. Allowed fields: {allowed}.")

    matched = 0
    for candidate in iter_candidates(source):
        if not required_fields.issubset(candidate.signal_fields):
            continue
        if require_html_table and not candidate.has_html_table:
            continue
        yield candidate
        matched += 1
        if matched == limit:
            return


def _project_path(path: Path) -> str:
    """Use project-relative paths where possible, without depending on one machine."""
    try:
        return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        return str(path)


def load_source_provenance(source: Path, report_dir: Path) -> SourceProvenance:
    """Read the cleaner report paired with one cleaned NDJSON source."""
    report = report_dir / f"{source.stem}.json"
    try:
        payload = json.loads(report.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ValueError(f"Missing cleaner report for {source}: {report}") from error
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid cleaner report JSON: {report}") from error
    except OSError as error:
        raise ValueError(f"Unable to read cleaner report: {report}") from error

    if not isinstance(payload, dict):
        raise ValueError(f"Cleaner report must contain a JSON object: {report}")
    source_archive = payload.get("source_file")
    source_sha256 = payload.get("source_sha256")
    cleaner_version = payload.get("cleaner_version")
    if not all(isinstance(value, str) and value.strip() for value in (source_archive, source_sha256, cleaner_version)):
        raise ValueError(f"Cleaner report is missing source provenance fields: {report}")

    return SourceProvenance(
        source_file=_project_path(source),
        source_report=_project_path(report),
        source_archive=_project_path(Path(source_archive)),
        source_sha256=source_sha256,
        cleaner_version=cleaner_version,
    )


def resolve_sources(inputs: list[Path], input_globs: list[str]) -> tuple[Path, ...]:
    """Resolve explicit files and glob patterns into a stable, unique source sequence."""
    sources = [*inputs]
    for pattern in input_globs:
        sources.extend(sorted(Path().glob(pattern)))
    if not sources:
        raise ValueError("Provide at least one --input or --input-glob value.")

    resolved: list[Path] = []
    seen: set[Path] = set()
    for source in sources:
        absolute = source.resolve()
        if absolute not in seen:
            resolved.append(source)
            seen.add(absolute)
    return tuple(resolved)


def iter_selected_candidates(
    sources: tuple[Path, ...],
    required_fields: frozenset[str],
    require_html_table: bool,
    limit: int,
    report_dir: Path,
    per_source_limit: int | None = None,
    unique_set_id: bool = False,
) -> Iterator[tuple[SourceProvenance, OpenFdaCandidate]]:
    """Stream matching candidates with report provenance and optional diversity limits."""
    if limit < 1:
        raise ValueError("limit must be positive.")
    if per_source_limit is not None and per_source_limit < 1:
        raise ValueError("per-source-limit must be positive.")
    unknown_fields = required_fields.difference(SIGNAL_FIELDS)
    if unknown_fields:
        allowed = ", ".join(SIGNAL_FIELDS)
        invalid = ", ".join(sorted(unknown_fields))
        raise ValueError(f"Unknown required field(s): {invalid}. Allowed fields: {allowed}.")

    matched = 0
    seen_set_ids: set[str] = set()
    for source in sources:
        provenance = load_source_provenance(source, report_dir)
        source_matched = 0
        for candidate in iter_candidates(source):
            if not required_fields.issubset(candidate.signal_fields):
                continue
            if require_html_table and not candidate.has_html_table:
                continue
            if unique_set_id and candidate.set_id and candidate.set_id in seen_set_ids:
                continue

            yield provenance, candidate
            matched += 1
            source_matched += 1
            if unique_set_id and candidate.set_id:
                seen_set_ids.add(candidate.set_id)
            if matched == limit:
                return
            if per_source_limit is not None and source_matched == per_source_limit:
                break


def candidate_payload(provenance: SourceProvenance, candidate: OpenFdaCandidate) -> dict[str, object]:
    """Serialize a candidate pool row with its exact cleaned-file provenance."""
    return {
        "source_file": provenance.source_file,
        "source_report": provenance.source_report,
        "source_archive": provenance.source_archive,
        "source_sha256": provenance.source_sha256,
        "cleaner_version": provenance.cleaner_version,
        "source_record_number": candidate.source_record_number,
        "title": candidate.title,
        "id": candidate.label_id,
        "set_id": candidate.set_id,
        "version": candidate.version,
        "effective_time": candidate.effective_time,
        "signal_fields": list(candidate.signal_fields),
        "html_source_field_count": candidate.html_source_field_count,
        "has_html_table": candidate.has_html_table,
    }


def write_candidate_pool(output: Path, candidates: Iterator[tuple[SourceProvenance, OpenFdaCandidate]]) -> int:
    """Atomically write JSONL output only to the explicitly requested destination."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    count = 0
    try:
        with NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=output.parent, suffix=".tmp") as temporary:
            temporary_path = Path(temporary.name)
            for provenance, candidate in candidates:
                temporary.write(json.dumps(candidate_payload(provenance, candidate), ensure_ascii=False, sort_keys=True) + "\n")
                count += 1
            temporary.flush()
        assert temporary_path is not None
        temporary_path.replace(output)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise
    return count


def print_candidate(candidate: OpenFdaCandidate) -> None:
    """Print a small, copyable selection record without exposing full label text."""
    print(f"source_record_number: {candidate.source_record_number}")
    print(f"title: {candidate.title}")
    print(f"id: {candidate.label_id or '(missing)'}")
    print(f"set_id: {candidate.set_id or '(missing)'}")
    print(f"version: {candidate.version or '(missing)'}")
    print(f"effective_time: {candidate.effective_time or '(missing)'}")
    print(f"signal_fields: {', '.join(candidate.signal_fields) or '(none)'}")
    print(f"html_source_fields: {candidate.html_source_field_count}")
    print(f"html_table: {'yes' if candidate.has_html_table else 'no'}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Stream-select compact OpenFDA pilot candidate summaries.")
    parser.add_argument(
        "--input",
        action="append",
        default=[],
        type=Path,
        help="One cleaned .ndjson file. Repeat for multiple files; each is never modified.",
    )
    parser.add_argument(
        "--input-glob",
        action="append",
        default=[],
        help="Glob for cleaned .ndjson files, relative to the project root. Repeat as needed.",
    )
    parser.add_argument(
        "--report-dir",
        type=Path,
        default=Path("data/openfda-reports"),
        help="Directory containing one cleaner report JSON per NDJSON file (default: data/openfda-reports).",
    )
    parser.add_argument(
        "--require-field",
        action="append",
        default=[],
        help="Require a key clinical field. Repeat this argument to require multiple fields.",
    )
    parser.add_argument(
        "--require-html-table",
        action="store_true",
        help="Only return records whose preserved HTML source contains a <table> element.",
    )
    parser.add_argument("--limit", type=int, default=10, help="Maximum matching records across all inputs (default: 10).")
    parser.add_argument(
        "--per-source-limit",
        type=int,
        help="Maximum matching records from each input file; use with --limit for a more diverse pool.",
    )
    parser.add_argument(
        "--unique-set-id",
        action="store_true",
        help="Keep at most one candidate for each non-empty OpenFDA set_id across all inputs.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Write matching records as JSONL to this explicit path instead of printing them.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        sources = resolve_sources(args.input, args.input_glob)
        selected = iter_selected_candidates(
            sources,
            frozenset(args.require_field),
            args.require_html_table,
            args.limit,
            args.report_dir,
            args.per_source_limit,
            args.unique_set_id,
        )
    except ValueError as error:
        print(f"Candidate search failed: {error}")
        return 1

    if args.output is not None:
        if args.output.resolve() in {source.resolve() for source in sources}:
            print("Candidate pool write failed: output path must not overwrite an input NDJSON file.")
            return 1
        try:
            count = write_candidate_pool(args.output, selected)
        except (OSError, ValueError) as error:
            print(f"Candidate pool write failed: {error}")
            return 1
        print(f"Wrote {count} candidate record(s) to {args.output}.")
        return 0

    try:
        candidates = list(selected)
    except (OSError, ValueError) as error:
        print(f"Candidate search failed: {error}")
        return 1
    if not candidates:
        print("No matching OpenFDA candidates found.")
        return 0
    for index, (provenance, candidate) in enumerate(candidates, start=1):
        if index > 1:
            print()
        print(f"=== Candidate {index} ===")
        print(f"source_file: {provenance.source_file}")
        print(f"source_report: {provenance.source_report}")
        print(f"source_sha256: {provenance.source_sha256}")
        print_candidate(candidate)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
