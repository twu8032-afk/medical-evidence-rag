"""Render one cleaned OpenFDA label as a read-only, human-reviewable Markdown document."""

from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from app.ingestion.openfda_label_name import extract_label_name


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
FIELD_HEADINGS = {
    "boxed_warning": "Boxed Warning",
    "dosage_and_administration": "Dosage and Administration",
    "contraindications": "Contraindications",
    "adverse_reactions": "Adverse Reactions",
    "adverse_reactions_table": "Adverse Reactions Table",
    "drug_interactions": "Drug Interactions",
    "pregnancy": "Pregnancy",
    "nursing": "Nursing",
    "pediatric_use": "Pediatric Use",
    "geriatric_use": "Geriatric Use",
}
WHITESPACE = re.compile(r"[ \t]+")
EXCESS_NEWLINES = re.compile(r"\n{3,}")


class CandidatePoolEntry:
    """One auditable request to render a cleaned OpenFDA record for review."""

    def __init__(
        self,
        *,
        source_file: str,
        source_path: Path,
        source_record_number: int,
        label_id: str,
        set_id: str,
        version: str,
        effective_time: str,
        source_sha256: str,
        cleaner_version: str,
        title: str = "OpenFDA drug label",
        signal_fields: tuple[str, ...] = (),
        has_html_table: bool = False,
    ) -> None:
        self.source_file = source_file
        self.source_path = source_path
        self.source_record_number = source_record_number
        self.label_id = label_id
        self.set_id = set_id
        self.version = version
        self.effective_time = effective_time
        self.source_sha256 = source_sha256
        self.cleaner_version = cleaner_version
        self.title = title
        self.signal_fields = signal_fields
        self.has_html_table = has_html_table


def selected_record(source: Path, record_number: int) -> dict[str, Any]:
    """Read one exact source_record_number without changing the NDJSON file."""
    if record_number < 1:
        raise ValueError("record-number must be positive.")
    try:
        with source.open("r", encoding="utf-8") as cleaned_file:
            for line_number, line in enumerate(cleaned_file, start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSON on NDJSON line {line_number}.") from error
                if payload.get("source_record_number") == record_number:
                    if not isinstance(payload, dict):
                        raise ValueError("Selected NDJSON record must be a JSON object.")
                    return payload
    except OSError as error:
        raise ValueError(f"Unable to read NDJSON file: {source}") from error
    raise ValueError(f"source_record_number {record_number} was not found in {source}.")


def _first_string(value: object) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return ""


class _ReadableMarkupParser(HTMLParser):
    """Conservatively render non-table OpenFDA markup without removing visible text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.list_depth = 0
        self.table_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "table":
            self.table_depth += 1
            return
        if self.table_depth:
            return
        if lower in {"paragraph", "p", "div"}:
            self.parts.append("\n\n")
        elif lower in {"br", "hr"}:
            self.parts.append("\n")
        elif lower in {"list", "ul", "ol"}:
            self.list_depth += 1
            self.parts.append("\n")
        elif lower in {"item", "li"}:
            self.parts.append("\n" + "  " * max(self.list_depth - 1, 0) + "- ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "table":
            self.table_depth = max(self.table_depth - 1, 0)
            return
        if self.table_depth:
            return
        if lower in {"paragraph", "p", "div", "item", "li"}:
            self.parts.append("\n")
        elif lower in {"list", "ul", "ol"}:
            self.list_depth = max(self.list_depth - 1, 0)
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.table_depth:
            self.parts.append(data)

    def text(self) -> str:
        normalized_lines = [WHITESPACE.sub(" ", line).strip() for line in "".join(self.parts).splitlines()]
        return EXCESS_NEWLINES.sub("\n\n", "\n".join(normalized_lines)).strip()


def readable_markup(value: str) -> str:
    """Convert OpenFDA HTML/XML fragments into readable Markdown-friendly text."""
    parser = _ReadableMarkupParser()
    try:
        parser.feed(value)
        parser.close()
        rendered = parser.text()
    except Exception:
        rendered = ""
    return rendered or value.strip()


class _StrictTableParser(HTMLParser):
    """Parse only simple rectangular HTML tables; reject colspan/rowspan ambiguity."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[tuple[list[str], list[list[str]]] | None] = []
        self._current_table: list[list[tuple[str, bool]]] | None = None
        self._row: list[tuple[str, bool]] | None = None
        self._cell_parts: list[str] | None = None
        self._cell_is_header = False
        self._invalid = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        attributes = {name.lower(): value for name, value in attrs}
        if lower == "table":
            if self._current_table is not None:
                self._invalid = True
            self._current_table = []
        elif lower == "tr" and self._current_table is not None:
            self._row = []
        elif lower in {"td", "th"} and self._row is not None:
            if attributes.get("colspan", "1") != "1" or attributes.get("rowspan", "1") != "1":
                self._invalid = True
            self._cell_parts = []
            self._cell_is_header = lower == "th"
        elif lower == "br" and self._cell_parts is not None:
            self._cell_parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in {"td", "th"} and self._row is not None and self._cell_parts is not None:
            text = WHITESPACE.sub(" ", "".join(self._cell_parts)).strip()
            self._row.append((text, self._cell_is_header))
            self._cell_parts = None
        elif lower == "tr" and self._current_table is not None and self._row is not None:
            if self._row:
                self._current_table.append(self._row)
            self._row = None
        elif lower == "table" and self._current_table is not None:
            if self._invalid or not self._current_table:
                self.tables.append(None)
            else:
                first_row = self._current_table[0]
                headers = [cell for cell, is_header in first_row]
                rows = self._current_table[1:]
                if not all(is_header for _, is_header in first_row) or not all(headers) or not rows:
                    self.tables.append(None)
                elif any(len(row) != len(headers) for row in rows):
                    self.tables.append(None)
                else:
                    self.tables.append((headers, [[cell for cell, _ in row] for row in rows]))
            self._current_table = None
            self._invalid = False

    def handle_data(self, data: str) -> None:
        if self._cell_parts is not None:
            self._cell_parts.append(data)


def markdown_tables(value: str) -> list[str | None]:
    """Return Markdown tables, or None for each unsafe/ambiguous source table."""
    parser = _StrictTableParser()
    try:
        parser.feed(value)
        parser.close()
    except Exception:
        return [None] if HTML_TABLE.search(value) else []
    if HTML_TABLE.search(value) and not parser.tables:
        return [None]
    rendered: list[str | None] = []
    for table in parser.tables:
        if table is None:
            rendered.append(None)
            continue
        headers, rows = table

        def markdown_row(cells: list[str]) -> str:
            return "| " + " | ".join(cell.replace("|", "\\|").replace("\n", " ") for cell in cells) + " |"

        rendered.append("\n".join([markdown_row(headers), markdown_row(["---"] * len(headers)), *[markdown_row(row) for row in rows]]))
    return rendered


def _heading(field: str) -> str:
    return FIELD_HEADINGS.get(field, field.removesuffix("_table").replace("_", " ").title())


def _review_text(value: object) -> str:
    if isinstance(value, str):
        return readable_markup(value)
    if isinstance(value, list):
        return "\n\n".join(text for item in value if (text := _review_text(item)))
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if text := _review_text(item):
                parts.append(f"**{key}:** {text}")
        return "\n\n".join(parts)
    return str(value) if value is not None else ""


def render_review(
    payload: dict[str, Any],
    source: Path,
    additional_provenance: dict[str, str] | None = None,
) -> str:
    """Create a provenance-preserving human review document for one cleaned record."""
    retrieval_fields = payload.get("retrieval_fields")
    metadata = payload.get("metadata")
    html_source_fields = payload.get("html_source_fields", {})
    if not isinstance(retrieval_fields, dict) or not isinstance(metadata, dict) or not isinstance(html_source_fields, dict):
        raise ValueError("Cleaned record requires retrieval_fields, metadata, and html_source_fields objects.")
    label = extract_label_name(payload)
    title = label["label_name"]
    html_values = [value for value in html_source_fields.values() if isinstance(value, str)]
    provenance = {
        "source_file": source.name,
        "source_record_number": payload.get("source_record_number", "(missing)"),
        "id": _first_string(metadata.get("id")) or "(missing)",
        "set_id": _first_string(metadata.get("set_id")) or "(missing)",
        "version": _first_string(metadata.get("version")) or "(missing)",
        "effective_time": _first_string(metadata.get("effective_time")) or "(missing)",
        "content_sha256": _first_string(payload.get("content_sha256")) or "(missing)",
    }
    if additional_provenance:
        provenance.update(additional_provenance)
    lines = [f"# {title}", "", "## Source", ""]
    lines.extend(f"- {field}: {value}" for field, value in provenance.items())
    lines.extend(
        [
            f"- label_name: {label['label_name']}",
            f"- label_name_source: {label['label_name_source']}",
        ]
    )
    lines.extend(["", "## Candidate signals", ""])
    for field in SIGNAL_FIELDS:
        lines.append(f"- {_heading(field)}: {'yes' if field in retrieval_fields else 'no'}")
    lines.extend(
        [
            f"- HTML source fields: {len(html_values)}",
            f"- HTML table: {'yes' if any(HTML_TABLE.search(value) for value in html_values) else 'no'}",
        ]
    )

    field_order = [*SIGNAL_FIELDS, *(field for field in retrieval_fields if field not in SIGNAL_FIELDS)]
    rendered_tables: list[tuple[str, str | None, str]] = []
    for field in field_order:
        value = retrieval_fields.get(field)
        if value is None:
            continue
        lines.extend(["", "---", "", f"## {_heading(field)}", ""])
        text = _review_text(value)
        if text:
            lines.append(text)
        for path, raw_html in html_source_fields.items():
            if not isinstance(path, str) or not isinstance(raw_html, str) or not path.startswith(f"{field}["):
                continue
            for table in markdown_tables(raw_html):
                rendered_tables.append((path, table, raw_html))

    if rendered_tables:
        lines.extend(["", "---", "", "## Tables", ""])
        for index, (path, table, raw_html) in enumerate(rendered_tables, start=1):
            lines.extend([f"### Table {index}: {path}", ""])
            if table is not None:
                lines.append(table)
            else:
                lines.extend(
                    [
                        "HTML table detected but could not be safely rendered; raw HTML preserved below.",
                        "",
                        "```html",
                        raw_html,
                        "```",
                    ]
                )
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_review(output: Path, document: str) -> None:
    """Atomically write a review only to the explicit output path."""
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=output.parent, suffix=".tmp") as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(document)
            temporary.flush()
        assert temporary_path is not None
        temporary_path.replace(output)
    except Exception:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise


def _candidate_string(payload: dict[str, object], field: str, line_number: int) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Candidate pool line {line_number} requires a non-empty {field!r} string.")
    return value.strip()


def _candidate_record_number(payload: dict[str, object], line_number: int) -> int:
    value = payload.get("source_record_number")
    if not isinstance(value, int) or value < 1:
        raise ValueError(f"Candidate pool line {line_number} requires a positive source_record_number.")
    return value


def review_filename(entry: CandidatePoolEntry) -> str:
    """Produce a stable readable name while retaining the source and record identity."""
    source_name = re.sub(r"[^A-Za-z0-9._-]+", "-", entry.source_path.stem).strip(".-") or "openfda-label"
    return f"{source_name}-record-{entry.source_record_number:06d}.md"


def read_candidate_pool(candidate_pool: Path, project_root: Path | None = None) -> tuple[CandidatePoolEntry, ...]:
    """Read an auditable candidate JSONL file without reading or changing its NDJSON sources."""
    root = (project_root or Path.cwd()).resolve()
    entries: list[CandidatePoolEntry] = []
    seen_records: set[tuple[Path, int]] = set()
    seen_targets: dict[str, int] = {}
    try:
        with candidate_pool.open("r", encoding="utf-8") as pool_file:
            for line_number, line in enumerate(pool_file, start=1):
                if not line.strip():
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError as error:
                    raise ValueError(f"Invalid JSON in candidate pool line {line_number}.") from error
                if not isinstance(payload, dict):
                    raise ValueError(f"Candidate pool line {line_number} must be a JSON object.")
                source_file = _candidate_string(payload, "source_file", line_number)
                source_path = Path(source_file)
                if not source_path.is_absolute():
                    source_path = root / source_path
                entry = CandidatePoolEntry(
                    source_file=source_file,
                    source_path=source_path.resolve(),
                    source_record_number=_candidate_record_number(payload, line_number),
                    label_id=_candidate_string(payload, "id", line_number),
                    set_id=_candidate_string(payload, "set_id", line_number),
                    version=_candidate_string(payload, "version", line_number),
                    effective_time=_candidate_string(payload, "effective_time", line_number),
                    source_sha256=_candidate_string(payload, "source_sha256", line_number),
                    cleaner_version=_candidate_string(payload, "cleaner_version", line_number),
                    title=_candidate_string(payload, "title", line_number) if "title" in payload else "OpenFDA drug label",
                    signal_fields=tuple(
                        field for field in payload.get("signal_fields", []) if isinstance(field, str) and field.strip()
                    ),
                    has_html_table=payload.get("has_html_table") is True,
                )
                record_key = (entry.source_path, entry.source_record_number)
                if record_key in seen_records:
                    raise ValueError(
                        f"Candidate pool line {line_number} duplicates source_file and source_record_number: "
                        f"{entry.source_file}#{entry.source_record_number}."
                    )
                target_name = review_filename(entry)
                if target_name in seen_targets:
                    raise ValueError(
                        f"Candidate pool line {line_number} conflicts with line {seen_targets[target_name]}: "
                        f"both would write {target_name}."
                    )
                seen_records.add(record_key)
                seen_targets[target_name] = line_number
                entries.append(entry)
    except OSError as error:
        raise ValueError(f"Unable to read candidate pool: {candidate_pool}") from error
    if not entries:
        raise ValueError(f"Candidate pool contains no records: {candidate_pool}")
    return tuple(entries)


def _assert_candidate_matches_record(entry: CandidatePoolEntry, payload: dict[str, Any]) -> None:
    """Reject stale or mismatched candidate metadata before producing a review."""
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        raise ValueError(f"Candidate {entry.source_file}#{entry.source_record_number} has no metadata object.")
    actual = {
        "id": _first_string(metadata.get("id")),
        "set_id": _first_string(metadata.get("set_id")),
        "version": _first_string(metadata.get("version")),
        "effective_time": _first_string(metadata.get("effective_time")),
    }
    expected = {
        "id": entry.label_id,
        "set_id": entry.set_id,
        "version": entry.version,
        "effective_time": entry.effective_time,
    }
    for field, expected_value in expected.items():
        if actual[field] != expected_value:
            raise ValueError(
                f"Candidate {entry.source_file}#{entry.source_record_number} does not match {field}: "
                f"pool={expected_value!r}, NDJSON={actual[field]!r}."
            )


def render_candidate_reviews(entries: tuple[CandidatePoolEntry, ...]) -> tuple[tuple[Path, str], ...]:
    """Render all requested reviews before writing any files, so record failures are explicit."""
    rendered: list[tuple[Path, str]] = []
    for entry in entries:
        try:
            payload = selected_record(entry.source_path, entry.source_record_number)
            _assert_candidate_matches_record(entry, payload)
            document = render_review(
                payload,
                entry.source_path,
                {
                    "source_file": entry.source_file,
                    "source_sha256": entry.source_sha256,
                    "cleaner_version": entry.cleaner_version,
                },
            )
        except ValueError as error:
            raise ValueError(f"Unable to render candidate {entry.source_file}#{entry.source_record_number}: {error}") from error
        rendered.append((Path(review_filename(entry)), document))
    return tuple(rendered)


def write_candidate_reviews(output_dir: Path, reviews: tuple[tuple[Path, str], ...]) -> int:
    """Write a prepared review batch only when no output file would be overwritten."""
    destinations = tuple(output_dir / relative_path for relative_path, _ in reviews)
    existing = [destination for destination in destinations if destination.exists()]
    if existing:
        raise ValueError(f"Review output already exists and will not be overwritten: {existing[0]}")
    for destination, (_, document) in zip(destinations, reviews, strict=True):
        write_review(destination, document)
    return len(reviews)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render one cleaned OpenFDA label as human-readable Markdown.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--input", type=Path, help="One cleaned .ndjson file. It is never modified.")
    mode.add_argument("--candidate-pool", type=Path, help="JSONL candidate pool to render as a non-overwriting review batch.")
    parser.add_argument("--record-number", type=int, help="Exact positive source_record_number to review with --input.")
    parser.add_argument("--output", type=Path, help="Optional explicit Markdown output path. Otherwise print to stdout.")
    parser.add_argument(
        "--review-dir",
        type=Path,
        default=Path("data/openfda-pilot/reviews"),
        help="Output directory for --candidate-pool reviews (default: data/openfda-pilot/reviews).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        if args.candidate_pool is not None:
            if args.output is not None:
                raise ValueError("--output cannot be used with --candidate-pool; use --review-dir instead.")
            entries = read_candidate_pool(args.candidate_pool)
            reviews = render_candidate_reviews(entries)
            count = write_candidate_reviews(args.review_dir, reviews)
            print(f"Wrote {count} review file(s) to {args.review_dir}.")
        else:
            if args.record_number is None:
                raise ValueError("--record-number is required with --input.")
            if args.output is not None and args.output.resolve() == args.input.resolve():
                raise ValueError("output path must not overwrite the input NDJSON file.")
            document = render_review(selected_record(args.input, args.record_number), args.input)
            if args.output is None:
                print(document, end="")
            else:
                write_review(args.output, document)
                print(f"Wrote review to {args.output}.")
    except (OSError, ValueError) as error:
        print(f"Review failed: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
