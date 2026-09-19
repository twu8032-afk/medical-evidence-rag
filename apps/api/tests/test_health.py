from fastapi.testclient import TestClient

from app.main import create_app


class ConnectedDatabase:
    async def check(self) -> bool:
        return True

    async def dispose(self) -> None:
        return None


class UnavailableDatabase:
    async def check(self) -> bool:
        return False

    async def dispose(self) -> None:
        return None


def test_health_check_returns_request_id_and_database_status_for_both_routes():
    with TestClient(create_app(database=ConnectedDatabase())) as client:
        for path in ("/health", "/api/health"):
            response = client.get(path, headers={"X-Request-ID": "test-request"})

            assert response.status_code == 200
            assert response.headers["X-Request-ID"] == "test-request"
            assert response.json() == {
                "status": "ok",
                "service": "api",
                "request_id": "test-request",
                "database": "connected",
            }


def test_health_check_returns_503_when_database_is_unavailable():
    with TestClient(create_app(database=UnavailableDatabase())) as client:
        response = client.get("/api/health")

    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["database"] == "unavailable"
