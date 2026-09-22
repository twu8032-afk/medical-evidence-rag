"""Pretty-print one selected NDJSON record without modifying its source file."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


def selected_record(source: Path, record_number: int) -> dict[str, Any]:
    """Read until the exact source_record_number is found in one NDJSON file."""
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


def print_record(payload: dict[str, Any]) -> None:
    """Render the complete record plus an unambiguous HTML-source section."""
    print("=== Selected OpenFDA cleaned NDJSON record ===")
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))

    html_source_fields = payload.get("html_source_fields")
    if not isinstance(html_source_fields, dict) or not html_source_fields:
        print("\n=== HTML source fields ===")
        print("None. This record contains no preserved HTML source fields.")
        return

    print(f"\n=== HTML source fields ({len(html_source_fields)}) ===")
    for field_path, html in html_source_fields.items():
        print(f"\n--- {field_path} ---")
        print(html if isinstance(html, str) else json.dumps(html, ensure_ascii=False, indent=2))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Pretty-print one selected OpenFDA cleaned NDJSON record.")
    parser.add_argument("--input", required=True, type=Path, help="One cleaned .ndjson file. It is never modified.")
    parser.add_argument("--record-number", required=True, type=int, help="Exact positive source_record_number to print.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        print_record(selected_record(args.input, args.record_number))
    except ValueError as error:
        print(f"Preview failed: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
