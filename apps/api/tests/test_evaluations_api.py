from datetime import date

from fastapi.testclient import TestClient
import pytest

from app.db.database import SqlAlchemyDatabase
from app.ingestion.service import import_markdown_document
from app.main import create_app
from app.api.evaluations import _code_revision
from app.api.evaluations import _evaluation_embedding_provider
from app.core.config import Settings
from test_document_import_service import import_command


@pytest.mark.asyncio
async def test_evaluation_api_returns_persisted_run_and_markdown_report(database_engine, test_database_url):
    await import_markdown_document(database_engine, import_command("2023.06.md", "2023.06", date(2023, 6, 1)))
    await import_markdown_document(database_engine, import_command("2024.03.md", "2024.03", date(2024, 3, 1)))

    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        created = client.post("/api/evaluations/runs", json={"dataset_name": "demo-baseline", "dataset_version": "v1"})
        assert created.status_code == 201
        payload = created.json()
        assert payload["dataset_scope"] == "demo-baseline"
        assert payload["status"] == "succeeded"
        assert payload["summary_metrics"]["case_count"] == 6
        assert payload["dataset_governance"]["annotation_version"] == "demo-baseline-v1"
        assert payload["dataset_governance"]["not_for_clinical_validation"] is True

        detail = client.get(f"/api/evaluations/runs/{payload['id']}")
        report = client.get(f"/api/evaluations/runs/{payload['id']}/report")

    assert detail.status_code == 200
    assert len(detail.json()["results"]) == 6
    assert report.status_code == 200
    assert "not clinical validation" in report.text
    assert "Annotation version: `demo-baseline-v1`" in report.text


@pytest.mark.asyncio
async def test_evaluation_api_rejects_unknown_dataset(database_engine, test_database_url):
    with TestClient(create_app(database=SqlAlchemyDatabase(test_database_url))) as client:
        response = client.post("/api/evaluations/runs", json={"dataset_name": "unknown", "dataset_version": "v1"})

    assert response.status_code == 422


def test_evaluation_code_revision_is_optional_when_packaged_without_git_metadata(tmp_path):
    packaged_module = tmp_path / "app" / "api" / "evaluations.py"
    packaged_module.parent.mkdir(parents=True)
    packaged_module.touch()

    assert _code_revision(packaged_module) is None


def test_openfda_evaluation_provider_uses_authorized_retry_limit(monkeypatch):
    captured: dict[str, object] = {}

    class Authorization:
        max_retry_per_request = 2

    monkeypatch.setattr(
        "app.api.evaluations.load_source_registry",
        lambda *args, **kwargs: (object(),),
    )
    monkeypatch.setattr(
        "app.api.evaluations.load_openfda_embedding_authorization",
        lambda *args, **kwargs: Authorization(),
    )

    def fake_provider(settings, max_retries=0):
        captured["max_retries"] = max_retries
        return object()

    monkeypatch.setattr("app.api.evaluations._embedding_provider", fake_provider)

    _evaluation_embedding_provider(Settings(embedding_api_key="test-key"), "openfda-controlled-pilot")

    assert captured["max_retries"] == 2


def test_evaluation_request_accepts_single_contributor_rrf_experiment():
    from app.schemas.evaluations import EvaluationRunRequest

    payload = EvaluationRunRequest(strategy="rrf", rrf_minimum_contributors=1)

    assert payload.rrf_minimum_contributors == 1
