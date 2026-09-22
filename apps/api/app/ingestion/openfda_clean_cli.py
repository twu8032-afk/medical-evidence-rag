"""Command-line entry point for one OpenFDA drug-label cleaning run."""

from __future__ import annotations

import argparse
from pathlib import Path

from app.ingestion.openfda_cleaner import OpenFdaCleaningError, clean_openfda_file


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Clean one OpenFDA drug-label JSON or single-JSON ZIP into traceable NDJSON."
    )
    parser.add_argument("--input", required=True, type=Path, help="One source .json or .zip file. It is never modified.")
    parser.add_argument("--output", required=True, type=Path, help="New cleaned .ndjson output file.")
    parser.add_argument("--report", required=True, type=Path, help="New JSON cleaning report file.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        statistics = clean_openfda_file(args.input, args.output, args.report)
    except (OSError, OpenFdaCleaningError) as error:
        print(f"Cleaning failed: {error}")
        return 1
    print(
        f"Completed: {statistics.output_records}/{statistics.input_records} records written. "
        f"Report: {args.report}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
