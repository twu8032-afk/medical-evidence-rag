from fastapi.testclient import TestClient

from app.db.database import SqlAlchemyDatabase
from app.main import create_app


def import_payload() -> dict[str, str]:
    return {
        "source_file_path": "alpanin/2024.03.md",
        "title": "阿尔法宁片说明书（虚构演示资料）",
        "organization": "示例药品资料中心",
        "document_type": "drug_label",
        "source_url": "https://example.invalid/documents/alpanin",
        "license_notice": "虚构演示资料，仅用于自动化测试和产品演示。",
        "version_label": "2024.03",
        "effective_date": "2024-03-01",
        "language": "zh-CN",
    }


def test_document_import_api_returns_traceable_job_and_status(test_database_url: str):
    database = SqlAlchemyDatabase(test_database_url)
    with TestClient(create_app(database=database)) as client:
        response = client.post(
            "/api/documents",
            json=import_payload(),
            headers={"X-Request-ID": "import-request"},
        )

        assert response.status_code == 201
        created = response.json()
        assert response.headers["X-Request-ID"] == "import-request"
        assert created["request_id"] == "import-request"
        assert created["status"] == "succeeded"
        assert created["document_version_status"] == "published"
        assert created["chunk_count"] == 2

        status_response = client.get(
            f"/api/ingestions/{created['ingestion_id']}",
            headers={"X-Request-ID": "status-request"},
        )

    assert status_response.status_code == 200
    assert status_response.json()["request_id"] == "status-request"
    assert status_response.json()["ingestion_id"] == created["ingestion_id"]
    assert status_response.json()["document_version_status"] == "published"
    assert status_response.json()["chunk_count"] == 2


def test_document_import_api_rejects_paths_outside_fixture_library(test_database_url: str):
    database = SqlAlchemyDatabase(test_database_url)
    payload = import_payload()
    payload["source_file_path"] = "../.env"

    with TestClient(create_app(database=database)) as client:
        response = client.post("/api/documents", json=payload)

    assert response.status_code == 422
    assert response.json()["detail"] == "Only fixture Markdown files are supported."
