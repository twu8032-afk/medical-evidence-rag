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


def test_cors_preflight_allows_no_cache_answer_requests_from_the_web_client():
    with TestClient(create_app(database=ConnectedDatabase())) as client:
        response = client.options(
            "/api/answers",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "cache-control, content-type, pragma",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    allowed_headers = response.headers["access-control-allow-headers"].casefold()
    assert "cache-control" in allowed_headers
    assert "content-type" in allowed_headers
    assert "pragma" in allowed_headers
