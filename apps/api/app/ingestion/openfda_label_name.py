"""Derive a human-readable OpenFDA label name without changing source data."""

from __future__ import annotations

from html.parser import HTMLParser
import re
from typing import Any, Iterable


DEFAULT_LABEL_NAME = "OpenFDA drug label"


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _strip_html(value: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(value)
        parser.close()
    except Exception:
        # Malformed markup should not prevent a label from receiving a name.
        return value
    return "".join(parser.parts)


def _display_value(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = re.sub(r"\s+", " ", _strip_html(value)).strip()
    return normalized or None


def _first_display_value(values: object) -> str | None:
    seen: set[str] = set()
    if isinstance(values, list):
        candidates: Iterable[object] = values
    else:
        candidates = (values,)
    for value in candidates:
        displayed = _display_value(value)
        if displayed is None or displayed in seen:
            continue
        seen.add(displayed)
        return displayed
    return None


def _first_repeated_prefix(value: str) -> str | None:
    """Extract the first product element from flattened SPL data elements.

    Some cleaned records contain the SPL array as one flattened string.  When
    the product element is repeated before the ingredient/excipient list, use
    that stable prefix instead of displaying the entire catalog as a title.
    """
    words = value.split()
    normalized = [word.casefold() for word in words]
    for start in range(1, min(6, len(words))):
        if normalized[start : start + start] == normalized[:start]:
            return " ".join(words[:start])
    return None


def _spl_product_name(values: object) -> str | None:
    """Return a readable first product element from SPL data elements."""
    displayed = _first_display_value(values)
    if displayed is None:
        return None
    return _first_repeated_prefix(displayed) or displayed


def _principal_display_name(values: object) -> str | None:
    """Return the first useful package-panel title, ignoring image markers."""
    if isinstance(values, list):
        candidates: Iterable[object] = values
    else:
        candidates = (values,)
    for value in candidates:
        displayed = _display_value(value)
        if displayed is None or displayed.casefold() == "image description":
            continue
        displayed = re.sub(r"^Package/Label Display Panel,\s*", "", displayed, flags=re.IGNORECASE)
        displayed = re.sub(r",\s*Part \d+ of \d+\s*$", "", displayed, flags=re.IGNORECASE)
        if displayed:
            return displayed
    return None


def _field_values(record: dict[str, Any], field: str) -> Iterable[tuple[object, str]]:
    """Yield compatible field locations from newest canonical data to legacy data."""
    metadata = record.get("metadata")
    retrieval_fields = record.get("retrieval_fields")
    metadata_openfda = metadata.get("openfda") if isinstance(metadata, dict) else None
    top_level_openfda = record.get("openfda")

    locations = (
        (metadata_openfda, f"metadata.openfda.{field}"),
        (top_level_openfda, f"openfda.{field}"),
        (metadata, f"metadata.{field}"),
        (retrieval_fields, f"retrieval_fields.{field}"),
        (record, field),
    )
    for container, location in locations:
        if isinstance(container, dict):
            yield container.get(field), location


def _source_name(location: str) -> str:
    if location.startswith("metadata.openfda."):
        return location.removeprefix("metadata.")
    if location.startswith("metadata."):
        return location.removeprefix("metadata.")
    return location


def _first_field_value(record: dict[str, Any], field: str) -> tuple[str, str] | None:
    for value, location in _field_values(record, field):
        displayed = _first_display_value(value)
        if displayed is not None:
            return displayed, _source_name(location)
    return None


def extract_label_name(record: object) -> dict[str, str]:
    """Return ``label_name`` and its source using a stable field priority.

    The input is only inspected. No field is removed or rewritten, so callers
    can attach the result to a canonical view while preserving the raw record
    and all provenance hashes.
    """
    if not isinstance(record, dict):
        return {"label_name": DEFAULT_LABEL_NAME, "label_name_source": "fallback"}

    for field, source in (
        ("brand_name", "openfda.brand_name"),
        ("generic_name", "openfda.generic_name"),
        ("product_ndc", "product_ndc"),
        ("package_ndc", "package_ndc"),
    ):
        candidate = _first_field_value(record, field)
        if candidate is not None:
            value, location = candidate
            return {"label_name": value, "label_name_source": location or source}

    for values, location in _field_values(record, "spl_product_data_elements"):
        spl_value = _spl_product_name(values)
        if spl_value is not None:
            return {"label_name": spl_value, "label_name_source": _source_name(location)}

    for values, location in _field_values(record, "package_label_principal_display_panel"):
        panel_value = _principal_display_name(values)
        if panel_value is not None:
            return {"label_name": panel_value, "label_name_source": _source_name(location)}

    candidate = _first_field_value(record, "title")
    if candidate is not None:
        value, location = candidate
        return {"label_name": value, "label_name_source": location}

    return {"label_name": DEFAULT_LABEL_NAME, "label_name_source": "fallback"}
