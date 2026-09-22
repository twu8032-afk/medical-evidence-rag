"""Explicitly import one selected cleaned OpenFDA label record."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.core.config import get_settings
from app.db.database import SqlAlchemyDatabase
from app.ingestion.service import DocumentImportError, OpenFdaImportCommand, import_openfda_label


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import exactly one selected OpenFDA cleaned NDJSON record.")
    parser.add_argument("--input", required=True, type=Path, help="One cleaned NDJSON file; it is never modified.")
    parser.add_argument("--record-number", required=True, type=int, help="Positive source_record_number selected for this pilot.")
    parser.add_argument("--source-uri", required=True, help="Relative URI of the original OpenFDA source archive or JSON snapshot.")
    parser.add_argument("--source-sha256", required=True, help="SHA-256 from the cleaner report for the original source archive or JSON.")
    parser.add_argument("--license-notice", required=True, help="Confirmed permitted-use notice retained with the evidence source.")
    parser.add_argument("--token-limit", type=int, default=700, help="Maximum tokens per paragraph/table chunk.")
    parser.add_argument("--overlap-tokens", type=int, default=100, help="Token overlap for oversized paragraph blocks.")
    return parser.parse_args()


def _selected_record(source: Path, record_number: int) -> bytes:
    if record_number < 1:
        raise ValueError("record-number must be positive.")
    with source.open("rb") as cleaned_file:
        for line in cleaned_file:
            try:
                payload = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError("Cleaned NDJSON contains an invalid JSON line.") from error
            if payload.get("source_record_number") == record_number:
                return line.rstrip(b"\r\n")
    raise ValueError("Selected source_record_number was not found in the cleaned NDJSON file.")


async def _run(args: argparse.Namespace) -> int:
    try:
        source_bytes = _selected_record(args.input, args.record_number)
    except (OSError, ValueError) as error:
        print(f"Selection failed: {error}")
        return 1
    database = SqlAlchemyDatabase(get_settings().database_url)
    try:
        imported = await import_openfda_label(
            database.engine,
            OpenFdaImportCommand(
                source_file_uri=args.source_uri,
                source_sha256=args.source_sha256,
                source_bytes=source_bytes,
                license_notice=args.license_notice,
                token_limit=args.token_limit,
                overlap_tokens=args.overlap_tokens,
            ),
        )
    except DocumentImportError as error:
        print(f"Import failed [{error.code}]: {error.detail}")
        return 1
    finally:
        await database.dispose()
    print(f"Imported one OpenFDA label: ingestion={imported.ingestion_id} chunks={imported.chunk_count}")
    return 0


def main() -> int:
    return asyncio.run(_run(parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
