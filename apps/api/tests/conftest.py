import asyncio
import os
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import get_settings
from app.db.testing import assert_test_database_url


def _asyncpg_url(sqlalchemy_url: str, database: str) -> str:
    prefix, _, remainder = sqlalchemy_url.partition("://")
    if prefix != "postgresql+asyncpg":
        raise ValueError("The database harness requires a postgresql+asyncpg URL.")
    base, _, _ = remainder.rpartition("/")
    return f"postgresql://{base}/{database}"


async def _ensure_test_database(database_url: str) -> None:
    assert_test_database_url(database_url)
    admin_url = _asyncpg_url(database_url, "postgres")
    test_url = _asyncpg_url(database_url, "medical_rag_test")
    connection = await asyncpg.connect(admin_url)
    try:
        exists = await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", "medical_rag_test")
        if not exists:
            await connection.execute('CREATE DATABASE "medical_rag_test"')
    finally:
        await connection.close()

    test_connection = await asyncpg.connect(test_url)
    try:
        await test_connection.execute("DROP SCHEMA public CASCADE")
        await test_connection.execute("CREATE SCHEMA public")
    finally:
        await test_connection.close()


def _upgrade_test_database(database_url: str) -> None:
    api_root = Path(__file__).resolve().parents[1]
    config = Config(str(api_root / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url)
    config.attributes["database_url"] = database_url
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
def test_database_url() -> str:
    database_url = os.environ.get("TEST_DATABASE_URL", get_settings().test_database_url)
    assert_test_database_url(database_url)
    asyncio.run(_ensure_test_database(database_url))
    _upgrade_test_database(database_url)
    return database_url


@pytest.fixture
async def database_engine(test_database_url: str):
    engine = create_async_engine(test_database_url)
    async def truncate_tables() -> None:
        async with engine.begin() as connection:
            for table in (
                "evaluation_case_results",
                "evaluation_runs",
                "query_audits",
                "evaluation_cases",
                "ingestion_jobs",
                "chunk_embeddings",
                "index_document_versions",
                "chunks",
                "sections",
                "document_versions",
                "source_documents",
                "index_versions",
            ):
                await connection.execute(text(f"TRUNCATE TABLE {table} CASCADE"))

    await truncate_tables()
    try:
        yield engine
    finally:
        await truncate_tables()
        await engine.dispose()
