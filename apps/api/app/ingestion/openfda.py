"""Canonical parsing and block-aware chunking for one cleaned OpenFDA label."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
from typing import Any


PARSER_VERSION = "openfda-canonical-v1"
CHUNKER_VERSION = "openfda-block-token-v1"
TOKEN_PATTERN = re.compile(r"\w+|[^\s\w]")
WHITESPACE = re.compile(r"\s+")

SECTION_HEADINGS = {
    "boxed_warning": "Boxed warning",
    "warnings": "Warnings and precautions",
    "contraindications": "Contraindications",
    "adverse_reactions": "Adverse reactions",
    "drug_interactions": "Drug interactions",
    "pregnancy": "Pregnancy",
    "nursing": "Nursing mothers",
    "pediatric_use": "Pediatric use",
    "geriatric_use": "Geriatric use",
    "dosage_and_administration": "Dosage and administration",
    "clinical_pharmacology": "Clinical pharmacology",
    "clinical_studies": "Clinical studies",
    "overdosage": "Overdosage",
    "abuse_and_overdosage": "Drug abuse and dependence",
    "description": "Description",
    "indications_and_usage": "Indications and usage",
    "how_supplied": "How supplied",
    "storage_and_handling": "Storage and handling",
    "patient_counseling_information": "Patient counseling information",
    "spl_unclassified_section": "SPL unclassified section",
}


class OpenFdaCanonicalizationError(ValueError):
    """Raised when a cleaned OpenFDA label cannot yield traceable evidence."""


@dataclass(frozen=True)
class OpenFdaBlock:
    content_type: str
    text: str
    locator: dict[str, object]


@dataclass(frozen=True)
class OpenFdaSection:
    section_path: tuple[str, ...]
    content_type: str
    text: str
    blocks: tuple[OpenFdaBlock, ...]


@dataclass(frozen=True)
class OpenFdaLabel:
    label_id: str
    set_id: str
    version: str
    effective_date: date
    title: str
    source_url: str
    sections: tuple[OpenFdaSection, ...]


@dataclass(frozen=True)
class OpenFdaChunk:
    section_path: tuple[str, ...]
    content_type: str
    text: str
    token_count: int
    source_locator: dict[str, object]


def _string(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _values(value: object) -> list[str]:
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, str) and item.strip()]
    return []


def _token_count(text: str) -> int:
    return len(TOKEN_PATTERN.findall(text))


class _HtmlTableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[tuple[str, bool]]] = []
        self._row: list[tuple[str, bool]] | None = None
        self._cell_parts: list[str] | None = None
        self._cell_is_header = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "tr":
            self._row = []
        elif tag.lower() in {"td", "th"} and self._row is not None:
            self._cell_parts = []
            self._cell_is_header = tag.lower() == "th"
        elif tag.lower() == "br" and self._cell_parts is not None:
            self._cell_parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        lower_tag = tag.lower()
        if lower_tag in {"td", "th"} and self._row is not None and self._cell_parts is not None:
            text = WHITESPACE.sub(" ", "".join(self._cell_parts)).strip()
            self._row.append((text, self._cell_is_header))
            self._cell_parts = None
        elif lower_tag == "tr" and self._row is not None:
            if any(cell for cell, _ in self._row):
                self.rows.append(self._row)
            self._row = None

    def handle_data(self, data: str) -> None:
        if self._cell_parts is not None:
            self._cell_parts.append(data)


def _table_text(headers: list[str], rows: list[list[str]]) -> str:
    header_line = " | ".join(headers)
    rendered_rows = [" | ".join(row) for row in rows]
    return "\n".join([header_line, *rendered_rows]) if rendered_rows else header_line


def _parse_html_table(value: str) -> tuple[list[str], list[list[str]]] | None:
    parser = _HtmlTableParser()
    try:
        parser.feed(value)
        parser.close()
    except Exception:
        return None
    if not parser.rows:
        return None
    first_row = parser.rows[0]
    if not first_row:
        return None
    headers = [cell or f"Column {index}" for index, (cell, _) in enumerate(first_row, start=1)]
    data_rows = [[cell for cell, _ in row] for row in parser.rows[1:]]
    if not any(data_rows) and not any(is_header for _, is_header in first_row):
        return None
    return headers, data_rows


def _stable_field_heading(field: str) -> str:
    if field in SECTION_HEADINGS:
        return SECTION_HEADINGS[field]
    return field.replace("_", " ").title()


def _parse_effective_date(value: object) -> date:
    raw = _string(value)
    if raw is None:
        raise OpenFdaCanonicalizationError("OpenFDA label requires metadata.effective_time for version traceability.")
    try:
        return datetime.strptime(raw, "%Y%m%d").date()
    except ValueError as error:
        raise OpenFdaCanonicalizationError("OpenFDA metadata.effective_time must use YYYYMMDD.") from error


def _label_title(metadata: dict[str, object]) -> str:
    openfda = metadata.get("openfda")
    if isinstance(openfda, dict):
        for field in ("brand_name", "generic_name", "substance_name"):
            values = _values(openfda.get(field))
            if values:
                return values[0]
    return "OpenFDA drug label"


def _matrix_table(value: object) -> tuple[list[str], list[list[str]]] | None:
    if not isinstance(value, list) or not value or not all(isinstance(row, list) for row in value):
        return None
    rows = [[str(cell).strip() for cell in row if str(cell).strip()] for row in value]
    if not rows or not rows[0] or len(rows) < 2:
        return None
    return rows[0], rows[1:]


def _nested_text(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        return [text for item in value for text in _nested_text(item)]
    if isinstance(value, dict):
        return [text for key in sorted(value) for text in _nested_text(value[key])]
    return []


def parse_cleaned_openfda_record(payload: object) -> OpenFdaLabel:
    """Convert one cleaned NDJSON record into canonical sections and blocks."""
    if not isinstance(payload, dict):
        raise OpenFdaCanonicalizationError("Cleaned OpenFDA record must be an object.")
    retrieval_fields = payload.get("retrieval_fields")
    metadata = payload.get("metadata")
    if not isinstance(retrieval_fields, dict) or not isinstance(metadata, dict):
        raise OpenFdaCanonicalizationError("Cleaned record requires retrieval_fields and metadata objects.")
    label_id = _string(metadata.get("id"))
    set_id = _string(metadata.get("set_id"))
    version = _string(metadata.get("version"))
    if not label_id or not set_id or not version:
        raise OpenFdaCanonicalizationError("OpenFDA label metadata requires id, set_id, and version.")
    source_record_number = payload.get("source_record_number")
    if not isinstance(source_record_number, int) or source_record_number < 1:
        raise OpenFdaCanonicalizationError("Cleaned record requires a positive source_record_number.")
    html_source_fields = payload.get("html_source_fields", {})
    if not isinstance(html_source_fields, dict) or not all(
        isinstance(path, str) and isinstance(value, str) for path, value in html_source_fields.items()
    ):
        raise OpenFdaCanonicalizationError("html_source_fields must map source paths to HTML strings.")

    sections: list[OpenFdaSection] = []
    for field, value in retrieval_fields.items():
        if not isinstance(field, str):
            continue
        heading = _stable_field_heading(field.removesuffix("_table"))
        path = (heading,)
        blocks: list[OpenFdaBlock] = []
        table = _matrix_table(value) if field.endswith("_table") else None
        if table is not None:
            headers, rows = table
            blocks.append(
                OpenFdaBlock(
                    content_type="table",
                    text=_table_text(headers, rows),
                    locator={"source_record_number": source_record_number, "field": field, "block_type": "table"},
                )
            )
        else:
            values = value if isinstance(value, list) else [value]
            for index, item in enumerate(values):
                raw_html = html_source_fields.get(f"{field}[{index}]")
                html_table = _parse_html_table(raw_html) if raw_html else None
                if html_table is not None:
                    headers, rows = html_table
                    blocks.append(
                        OpenFdaBlock(
                            content_type="table",
                            text=_table_text(headers, rows),
                            locator={
                                "source_record_number": source_record_number,
                                "field": field,
                                "value_index": index,
                                "block_type": "table",
                            },
                        )
                    )
                    continue
                for text in _nested_text(item):
                    blocks.append(
                        OpenFdaBlock(
                            content_type="paragraph",
                            text=text,
                            locator={
                                "source_record_number": source_record_number,
                                "field": field,
                                "value_index": index,
                                "block_type": "paragraph",
                            },
                        )
                    )
        if blocks:
            sections.append(
                OpenFdaSection(
                    section_path=path,
                    content_type="table" if all(block.content_type == "table" for block in blocks) else "text",
                    text="\n\n".join(block.text for block in blocks),
                    blocks=tuple(blocks),
                )
            )
    if not sections:
        raise OpenFdaCanonicalizationError("OpenFDA label contains no canonical retrievable blocks.")
    return OpenFdaLabel(
        label_id=label_id,
        set_id=set_id,
        version=version,
        effective_date=_parse_effective_date(metadata.get("effective_time")),
        title=_label_title(metadata),
        source_url=f"https://api.fda.gov/drug/label.json?search=id:%22{label_id}%22",
        sections=tuple(sections),
    )


def _split_text(text: str, token_limit: int, overlap_tokens: int) -> list[str]:
    tokens = TOKEN_PATTERN.findall(text)
    if len(tokens) <= token_limit:
        return [text]
    chunks: list[str] = []
    start = 0
    step = token_limit - overlap_tokens
    while start < len(tokens):
        chunks.append(" ".join(tokens[start : start + token_limit]))
        if start + token_limit >= len(tokens):
            break
        start += step
    return chunks


def chunk_openfda_label(
    label: OpenFdaLabel,
    token_limit: int = 700,
    overlap_tokens: int = 100,
) -> tuple[OpenFdaChunk, ...]:
    """Pack paragraphs and table rows without crossing canonical section boundaries."""
    if token_limit < 1 or overlap_tokens < 0 or overlap_tokens >= token_limit:
        raise ValueError("token_limit must be positive and exceed overlap_tokens.")
    chunks: list[OpenFdaChunk] = []
    for section in label.sections:
        for block_index, block in enumerate(section.blocks, start=1):
            if block.content_type == "table":
                table_lines = block.text.splitlines()
                header = table_lines[0]
                rows = table_lines[1:]
                current_rows: list[str] = []
                for row in rows or [""]:
                    candidate = "\n".join([header, *current_rows, row]).strip()
                    if current_rows and _token_count(candidate) > token_limit:
                        text = "\n".join([header, *current_rows])
                        chunks.append(
                            OpenFdaChunk(
                                section_path=section.section_path,
                                content_type="table",
                                text=text,
                                token_count=_token_count(text),
                                source_locator={**block.locator, "block_index": block_index, "header_repeated": True},
                            )
                        )
                        current_rows = [row]
                    else:
                        current_rows.append(row)
                text = "\n".join([header, *current_rows]).strip()
                if text:
                    chunks.append(
                        OpenFdaChunk(
                            section_path=section.section_path,
                            content_type="table",
                            text=text,
                            token_count=_token_count(text),
                            source_locator={**block.locator, "block_index": block_index, "header_repeated": True},
                        )
                    )
                continue
            for text in _split_text(block.text, token_limit, overlap_tokens):
                chunks.append(
                    OpenFdaChunk(
                        section_path=section.section_path,
                        content_type=block.content_type,
                        text=text,
                        token_count=_token_count(text),
                        source_locator={**block.locator, "block_index": block_index},
                    )
                )
    if not chunks:
        raise OpenFdaCanonicalizationError("OpenFDA label produced no chunks.")
    return tuple(chunks)


def canonical_content_sha256(label: OpenFdaLabel) -> str:
    payload = [
        {"section_path": section.section_path, "content_type": section.content_type, "text": section.text}
        for section in label.sections
    ]
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()
