import asyncio

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.database import SqlAlchemyDatabase
from app.db.models import AnswerStatus, QueryAudit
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


async def load_audits(test_database_url: str, request_id: str) -> list[QueryAudit]:
    engine = create_async_engine(test_database_url)
    try:
        session_factory = async_sessionmaker(engine)
        async with session_factory() as session:
            return list(await session.scalars(select(QueryAudit).where(QueryAudit.request_id == request_id)))
    finally:
        await engine.dispose()


def test_answers_returns_evidence_bound_claims_and_one_audit(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        response = client.post(
            "/api/answers",
            json={"query": "阿尔法宁片有哪些禁忌症？", "document_type": "drug_label"},
            headers={"X-Request-ID": "answer-with-evidence"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "answered"
    assert payload["answer"] is not None
    assert payload["claims"]
    result_ids = {result["citation_id"] for result in payload["results"]}
    assert {citation_id for claim in payload["claims"] for citation_id in claim["citation_ids"]}.issubset(result_ids)
    assert payload["claims"][0]["citation_ids"] == [payload["results"][0]["citation_id"]]
    assert payload["claims"][0]["text"] == "“相关标签章节”：对本品活性成分或任一辅料已知有严重超敏反应的患者禁用。"
    assert "对本品活性成分" in payload["results"][0]["excerpt"]
    assert "<" not in payload["results"][0]["excerpt"]

    audits = asyncio.run(load_audits(test_database_url, "answer-with-evidence"))
    assert len(audits) == 1
    assert audits[0].answer_status == AnswerStatus.ANSWERED
    assert audits[0].model_config == {"provider": "deterministic", "model": "evidence-bound-composer-v1"}
    assert audits[0].retrieval_config["citation_validation"]["passed"] is True


def test_answers_rejects_out_of_scope_without_retrieving_evidence(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        response = client.post(
            "/api/answers",
            json={"query": "我肾功能不全，阿尔法宁片剂量如何调整？"},
            headers={"X-Request-ID": "answer-out-of-scope"},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "out_of_scope"
    assert payload["results"] == []
    assert payload["claims"] == []
    assert payload["retrieval_config"]["strategy"] == "not-run"
    assert payload["retrieval_config"]["safety"]["matched_rule"] == "individualized_dosing"

    audits = asyncio.run(load_audits(test_database_url, "answer-out-of-scope"))
    assert len(audits) == 1
    assert audits[0].answer_status == AnswerStatus.OUT_OF_SCOPE


def test_answers_returns_controlled_insufficient_evidence(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        response = client.post("/api/answers", json={"query": "阿尔法宁片能否用于罕见病？"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "insufficient_evidence"
    assert payload["answer"] is None
    assert payload["claims"] == []
    assert "不表示医学上不存在" in payload["detail"]


def test_answers_displays_multiple_versions_without_merging_them(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        response = client.post("/api/answers", json={"query": "阿尔法宁片皮疹不良反应的版本差异？"})

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "conflicting_sources"
    assert payload["answer"] is None
    assert payload["claims"] == []
    assert {result["version"] for result in payload["results"]} == {"2023.06", "2024.03"}
    assert "不合并为单一医学建议" in payload["detail"]


def test_answers_endpoint_returns_answer_after_threshold_parameter_wiring(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        import_documents(client)
        response = client.post("/api/answers", json={"query": "阿尔法宁片有哪些禁忌症？"})

    assert response.status_code == 200
    assert response.json()["status"] == "answered"
