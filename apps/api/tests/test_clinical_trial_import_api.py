from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.database import SqlAlchemyDatabase
from app.main import create_app


def _settings() -> Settings:
    return Settings(
        source_registry_root="source/_registry",
        source_registry_manifest_path="docs/source-registry.json",
        source_pilot_manifest_path="docs/source-pilots/clinicaltrials-v1.json",
    )


def test_clinical_trial_import_api_rejects_unlisted_nct_id_without_reading_source(test_database_url: str):
    database = SqlAlchemyDatabase(test_database_url)
    with TestClient(create_app(settings=_settings(), database=database)) as client:
        response = client.post(
            "/api/clinical-trials/imports",
            json={"nct_id": "NCT99999999"},
            headers={"X-Request-ID": "unlisted-clinical-trial"},
        )

    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "unlisted-clinical-trial"
    assert response.json()["detail"] == "The requested NCT ID is not part of the frozen authorized pilot."


def test_clinical_trial_import_api_requires_a_valid_nct_id_shape(test_database_url: str):
    database = SqlAlchemyDatabase(test_database_url)
    with TestClient(create_app(settings=_settings(), database=database)) as client:
        response = client.post("/api/clinical-trials/imports", json={"nct_id": "../NCT01059123"})

    assert response.status_code == 422
