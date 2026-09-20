"""Run a versioned evaluation from the command line."""

import argparse
import asyncio
import json

from app.core.config import get_settings
from app.db.database import SqlAlchemyDatabase
from app.db.models import RetrievalStrategy
from app.evaluation.catalog import load_fixture_dataset
from app.evaluation.service import EvaluationRunCommand, run_evaluation


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run a frozen evidence-retrieval evaluation dataset.")
    parser.add_argument("--dataset-name", default="demo-baseline")
    parser.add_argument("--dataset-version", default="v1")
    parser.add_argument("--strategy", choices=["keyword", "vector"], default="keyword")
    parser.add_argument("--limit", type=int, default=10)
    return parser.parse_args()


async def main() -> None:
    args = parse_args()
    database = SqlAlchemyDatabase(get_settings().database_url)
    try:
        run = await run_evaluation(
            database.engine,
            EvaluationRunCommand(
                dataset=load_fixture_dataset(args.dataset_name, args.dataset_version),
                strategy=RetrievalStrategy(args.strategy),
                limit=args.limit,
            ),
        )
        print(json.dumps({"run_id": str(run.id), "summary_metrics": run.summary_metrics}, ensure_ascii=False, indent=2))
    finally:
        await database.dispose()


if __name__ == "__main__":
    asyncio.run(main())
