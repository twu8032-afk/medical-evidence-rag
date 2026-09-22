"""Stream and normalize one OpenFDA drug-label export without mutating its source."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict, dataclass
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Any, TextIO
from zipfile import ZipFile


RESULTS_ARRAY_START = re.compile(r'"results"\s*:\s*\[')
HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WHITESPACE = re.compile(r"\s+")

# These values remain available for traceability, but are excluded from normal retrieval text.
NON_RETRIEVAL_FIELDS = frozenset(
    {
        "openfda",
        "id",
        "set_id",
        "version",
        "effective_time",
        "spl_product_data_elements",
        "spl_indexing_data_elements",
        "package_label_principal_display_panel",
    }
)


class OpenFdaCleaningError(ValueError):
    """Raised when a source cannot safely produce a complete cleaned output."""


class _HtmlTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"br", "p", "div", "li", "tr", "td", "th"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"p", "div", "li", "tr"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


@dataclass
class CleaningStatistics:
    input_records: int = 0
    output_records: int = 0
    removed_empty_values: int = 0
    removed_invalid_strings: int = 0
    html_normalized_strings: int = 0


def _normalize_string(value: str, statistics: CleaningStatistics) -> str | None:
    if "\ufffd" in value:
        statistics.removed_invalid_strings += 1
        return None

    without_controls = CONTROL_CHARACTERS.sub("", value)
    if HTML_TAG.search(without_controls):
        parser = _HtmlTextExtractor()
        try:
            parser.feed(without_controls)
            parser.close()
        except Exception:
            pass
        else:
            without_controls = "".join(parser.parts)
            statistics.html_normalized_strings += 1

    normalized = WHITESPACE.sub(" ", unescape(without_controls)).strip()
    if not normalized:
        statistics.removed_empty_values += 1
        return None
    return normalized


def clean_value(value: Any, statistics: CleaningStatistics) -> Any | None:
    """Remove only empty, invalid, or formatting-only values recursively."""
    if value is None:
        statistics.removed_empty_values += 1
        return None
    if isinstance(value, str):
        return _normalize_string(value, statistics)
    if isinstance(value, list):
        cleaned_items = [cleaned for item in value if (cleaned := clean_value(item, statistics)) is not None]
        if not cleaned_items:
            statistics.removed_empty_values += 1
            return None
        return cleaned_items
    if isinstance(value, dict):
        cleaned_mapping = {
            key: cleaned
            for key, item in value.items()
            if isinstance(key, str) and (cleaned := clean_value(item, statistics)) is not None
        }
        if not cleaned_mapping:
            statistics.removed_empty_values += 1
            return None
        return cleaned_mapping
    return value


def _html_source_fields(value: Any, path: str = "") -> dict[str, str]:
    """Retain original HTML only where later structure-aware parsing needs it."""
    fields: dict[str, str] = {}
    if isinstance(value, str):
        if path and HTML_TAG.search(value):
            fields[path] = value
        return fields
    if isinstance(value, list):
        for index, item in enumerate(value):
            fields.update(_html_source_fields(item, f"{path}[{index}]"))
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str):
                child_path = f"{path}.{key}" if path else key
                fields.update(_html_source_fields(item, child_path))
    return fields


def _text_fragments(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _text_fragments(item)
    elif isinstance(value, dict):
        for key in sorted(value):
            yield from _text_fragments(value[key])


def _content_hash(value: Any) -> str | None:
    text = "\n".join(_text_fragments(value))
    return sha256(text.encode("utf-8")).hexdigest() if text else None


def _file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def clean_record(record: object, source_record_number: int, statistics: CleaningStatistics) -> dict[str, object] | None:
    """Create one loss-aware normalized record without deduplicating its text."""
    if not isinstance(record, dict):
        return None
    cleaned = clean_value(record, statistics)
    if not isinstance(cleaned, dict):
        return None
    retrieval_fields = {key: value for key, value in cleaned.items() if key not in NON_RETRIEVAL_FIELDS}
    metadata = {key: value for key, value in cleaned.items() if key in NON_RETRIEVAL_FIELDS}
    if not retrieval_fields:
        return None
    html_source_fields = {
        path: value
        for path, value in _html_source_fields(record).items()
        if path.split(".", 1)[0].split("[", 1)[0] in retrieval_fields
    }
    return {
        "source_record_number": source_record_number,
        "content_sha256": _content_hash(retrieval_fields),
        "retrieval_fields": retrieval_fields,
        "metadata": metadata,
        "html_source_fields": html_source_fields,
    }


def _open_source(path: Path) -> tuple[TextIO, ZipFile | None]:
    if path.suffix.lower() != ".zip":
        return path.open("r", encoding="utf-8"), None
    archive = ZipFile(path)
    members = [member for member in archive.infolist() if not member.is_dir() and member.filename.lower().endswith(".json")]
    if len(members) != 1:
        archive.close()
        raise OpenFdaCleaningError("A ZIP source must contain exactly one JSON file.")
    return io.TextIOWrapper(archive.open(members[0]), encoding="utf-8"), archive


def iter_openfda_records(source: TextIO) -> Iterator[object]:
    """Yield `results` entries from an OpenFDA export without loading the array."""
    prefix = ""
    while chunk := source.read(64 * 1024):
        prefix += chunk
        match = RESULTS_ARRAY_START.search(prefix)
        if match:
            prefix = prefix[match.end() :]
            break
    else:
        raise OpenFdaCleaningError('OpenFDA source has no top-level "results" array.')

    decoder = json.JSONDecoder()
    buffer = prefix
    while True:
        buffer = buffer.lstrip()
        if buffer.startswith("]"):
            return
        if buffer.startswith(","):
            buffer = buffer[1:].lstrip()
        try:
            record, end = decoder.raw_decode(buffer)
        except json.JSONDecodeError:
            chunk = source.read(64 * 1024)
            if not chunk:
                raise OpenFdaCleaningError("OpenFDA results array is incomplete or invalid JSON.")
            buffer += chunk
            continue
        yield record
        buffer = buffer[end:]


def clean_openfda_file(source_path: Path, output_path: Path, report_path: Path) -> CleaningStatistics:
    """Write NDJSON and a report atomically; never mutate the source snapshot."""
    resolved_source = source_path.resolve()
    resolved_output = output_path.resolve()
    resolved_report = report_path.resolve()
    if resolved_source in {resolved_output, resolved_report}:
        raise OpenFdaCleaningError("The cleaned output and report paths must not overwrite the source file.")
    if resolved_output == resolved_report:
        raise OpenFdaCleaningError("The cleaned output path and report path must be different.")
    if output_path.exists() or report_path.exists():
        raise OpenFdaCleaningError("The cleaned output or report already exists; choose new paths.")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    statistics = CleaningStatistics()
    source, archive = _open_source(source_path)
    try:
        temporary_path: Path | None = None
        try:
            with NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=output_path.parent, suffix=".tmp") as temporary:
                temporary_path = Path(temporary.name)
                for record_number, record in enumerate(iter_openfda_records(source), start=1):
                    statistics.input_records += 1
                    cleaned = clean_record(record, record_number, statistics)
                    if cleaned is None:
                        continue
                    temporary.write(json.dumps(cleaned, ensure_ascii=False, separators=(",", ":")) + "\n")
                    statistics.output_records += 1
                temporary.flush()
                os.fsync(temporary.fileno())
            assert temporary_path is not None
            temporary_path.replace(output_path)
        except Exception:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            raise
    finally:
        source.close()
        if archive is not None:
            archive.close()

    report = {
        "source_file": str(source_path),
        "source_sha256": _file_sha256(source_path),
        "output_file": str(output_path),
        "cleaner_version": "openfda-label-cleaner-v1",
        "deduplication": "No physical deletion. Use content_sha256 only to deduplicate retrieval or embedding input later.",
        **asdict(statistics),
    }
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return statistics
