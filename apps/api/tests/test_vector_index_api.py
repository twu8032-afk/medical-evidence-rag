from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.database import SqlAlchemyDatabase
from app.main import create_app


def test_vector_index_reports_missing_embedding_credentials(database_engine, test_database_url):
    settings = Settings(
        database_url=test_database_url,
        test_database_url=test_database_url,
        embedding_api_key=None,
    )
    with TestClient(create_app(settings=settings, database=SqlAlchemyDatabase(test_database_url))) as client:
        response = client.post("/api/indexes/vector", json={"label": "missing-key-index"})

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "embedding_not_configured"


def test_vector_search_reports_missing_embedding_credentials(database_engine, test_database_url):
    settings = Settings(
        database_url=test_database_url,
        test_database_url=test_database_url,
        embedding_api_key=None,
    )
    with TestClient(create_app(settings=settings, database=SqlAlchemyDatabase(test_database_url))) as client:
        response = client.get("/api/evidence/search", params={"query": "禁忌症", "strategy": "vector"})

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "embedding_not_configured"
