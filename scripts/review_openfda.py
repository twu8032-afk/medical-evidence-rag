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


def render_review(payload: dict[str, Any], source: Path) -> str:
    """Create a provenance-preserving human review document for one cleaned record."""
    retrieval_fields = payload.get("retrieval_fields")
    metadata = payload.get("metadata")
    html_source_fields = payload.get("html_source_fields", {})
    if not isinstance(retrieval_fields, dict) or not isinstance(metadata, dict) or not isinstance(html_source_fields, dict):
        raise ValueError("Cleaned record requires retrieval_fields, metadata, and html_source_fields objects.")
    openfda = metadata.get("openfda")
    title = ""
    if isinstance(openfda, dict):
        for field in ("brand_name", "generic_name", "substance_name"):
            if title := _first_string(openfda.get(field)):
                break
    title = title or "OpenFDA drug label"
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
    lines = [f"# {title}", "", "## Source", ""]
    lines.extend(f"- {field}: {value}" for field, value in provenance.items())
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


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render one cleaned OpenFDA label as human-readable Markdown.")
    parser.add_argument("--input", required=True, type=Path, help="One cleaned .ndjson file. It is never modified.")
    parser.add_argument("--record-number", required=True, type=int, help="Exact positive source_record_number to review.")
    parser.add_argument("--output", type=Path, help="Optional explicit Markdown output path. Otherwise print to stdout.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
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
