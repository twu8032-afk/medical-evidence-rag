"""Write a database-free canonicalization report for selected OpenFDA records."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
API_ROOT = PROJECT_ROOT / "apps" / "api"
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.ingestion.openfda_preflight import OpenFdaPreflightError, run_openfda_preflight


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Preflight a pending OpenFDA controlled-pilot selection without import or embedding.")
    parser.add_argument("--selection-draft", required=True, type=Path, help="Pending OpenFDA selection draft.")
    parser.add_argument("--output", required=True, type=Path, help="New preflight JSON report; existing files are not overwritten.")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.output.exists():
        print(f"Preflight failed: output already exists: {args.output}")
        return 1
    try:
        report = run_openfda_preflight(args.selection_draft, PROJECT_ROOT)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except (OSError, OpenFdaPreflightError, ValueError) as error:
        print(f"Preflight failed: {error}")
        return 1
    print(f"Preflighted {len(report['records'])} OpenFDA record(s) without database, embedding, or index access.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
