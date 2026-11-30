import asyncio
from datetime import datetime, timedelta, timezone
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.database import SqlAlchemyDatabase
from app.db.models import (
    AnswerStatus,
    DocumentVersion,
    DocumentVersionStatus,
    IndexStatus,
    IndexVersion,
    IngestionJob,
    IngestionStatus,
    QueryAudit,
)
from app.main import create_app


def import_payload(version: str, effective_date: str) -> dict[str, str]:
    return {
        "source_file_path": f"alpanin/{version}.md",
        "title": "阿尔法宁片说明书（虚构演示资料）",
        "organization": "示例药品资料中心",
        "document_type": "drug_label",
        "source_url": "https://example.invalid/documents/alpanin",
        "license_notice": "虚构演示资料，仅用于自动化测试和产品演示。",
        "version_label": version,
        "effective_date": effective_date,
        "language": "zh-CN",
    }


def import_documents(client: TestClient) -> None:
    client.post("/api/documents", json=import_payload("2023.06", "2023-06-01"))
    client.post("/api/documents", json=import_payload("2024.03", "2024-03-01"))


def test_search_returns_published_evidence_and_version_filters(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        response = client.get(
            "/api/evidence/search",
            params={"query": "阿尔法宁片皮疹不良反应", "version": "2023.06", "limit": 5},
            headers={"X-Request-ID": "search-2023"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert response.headers["X-Request-ID"] == "search-2023"
    assert payload["request_id"] == "search-2023"
    assert payload["strategy"] == "keyword"
    assert payload["total_candidates"] == 1
    assert [result["version"] for result in payload["results"]] == ["2023.06"]
    assert payload["results"][0]["page_start"] == 18
    assert "皮疹" in payload["results"][0]["matched_terms"]
    assert len(payload["index_version_ids"]) == 1


def test_search_uses_latest_successful_ingestion_without_duplicate_candidates(database_engine, test_database_url):
    async def add_newer_successful_ingestion() -> UUID:
        engine = create_async_engine(test_database_url)
        try:
            session_factory = async_sessionmaker(engine)
            async with session_factory.begin() as session:
                document_version = await session.scalar(
                    select(DocumentVersion).where(DocumentVersion.version_label == "2023.06")
                )
                assert document_version is not None
                latest_index = IndexVersion(
                    label="search-deduplication-test-index",
                    status=IndexStatus.PUBLISHED,
                    chunking_config={},
                    embedding_config={},
                    document_count=1,
                    chunk_count=1,
                    embedded_chunk_count=1,
                )
                session.add(latest_index)
                await session.flush()
                latest_index_id = latest_index.id
                completed_at = datetime.now(timezone.utc) + timedelta(minutes=1)
                session.add(
                    IngestionJob(
                        document_version_id=document_version.id,
                        index_version_id=latest_index_id,
                        status=IngestionStatus.SUCCEEDED,
                        input_manifest={},
                        started_at=completed_at - timedelta(seconds=1),
                        finished_at=completed_at,
                    )
                )
            return latest_index_id
        finally:
            await engine.dispose()

    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)

    latest_index_id = asyncio.run(add_newer_successful_ingestion())

    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        response = client.get(
            "/api/evidence/search",
            params={"query": "阿尔法宁片皮疹不良反应", "version": "2023.06", "limit": 5},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["total_candidates"] == 1
    assert len(payload["results"]) == 1
    assert len({result["citation_id"] for result in payload["results"]}) == 1
    assert payload["index_version_ids"] == [str(latest_index_id)]


def test_search_excludes_unpublished_versions_and_audits_empty_results(database_engine, test_database_url):
    async def mark_2024_unpublished() -> None:
        engine = create_async_engine(test_database_url)
        try:
            session_factory = async_sessionmaker(engine)
            async with session_factory.begin() as session:
                await session.execute(
                    update(DocumentVersion)
                    .where(DocumentVersion.version_label == "2024.03")
                    .values(status=DocumentVersionStatus.PARSED)
                )
        finally:
            await engine.dispose()

    async def load_audit() -> QueryAudit:
        engine = create_async_engine(test_database_url)
        try:
            session_factory = async_sessionmaker(engine)
            async with session_factory() as session:
                audit = await session.scalar(select(QueryAudit).where(QueryAudit.request_id == "empty-search"))
        finally:
            await engine.dispose()
        assert audit is not None
        return audit

    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        asyncio.run(mark_2024_unpublished())
        unpublished_response = client.get("/api/evidence/search", params={"query": "禁忌症"})
        empty_response = client.get(
            "/api/evidence/search",
            params={"query": "罕见病"},
            headers={"X-Request-ID": "empty-search"},
        )

    assert unpublished_response.status_code == 200
    assert unpublished_response.json()["results"] == []
    assert empty_response.status_code == 200
    assert empty_response.json()["results"] == []

    audit = asyncio.run(load_audit())
    assert audit.answer_status == AnswerStatus.INSUFFICIENT_EVIDENCE
    assert audit.retrieval_config["strategy"] == "keyword-structured-field-pruning-v2"
    assert audit.model_config == {"provider": "none", "strategy": "keyword-baseline"}
    assert audit.latency_ms is not None


def test_citation_detail_returns_source_context_and_metadata(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        search_response = client.get("/api/evidence/search", params={"query": "禁忌症"})
        citation_id = search_response.json()["results"][0]["citation_id"]
        response = client.get(f"/api/citations/{citation_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["citation_id"] == citation_id
    assert payload["section_path"] == ["4.3 禁忌症"]
    assert payload["page_start"] == 12
    assert "严重超敏反应" in payload["text"]
    assert "严重超敏反应" in payload["section_text"]
    assert payload["license_notice"] == "虚构演示资料，仅用于自动化测试和产品演示。"
