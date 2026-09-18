from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse

from app.schemas.health import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health_check(request: Request) -> HealthResponse | JSONResponse:
    database_connected = await request.app.state.database.check()
    response = HealthResponse(
        status="ok" if database_connected else "unavailable",
        service="api",
        request_id=request.state.request_id,
        database="connected" if database_connected else "unavailable",
    )
    if database_connected:
        return response

    return JSONResponse(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, content=response.model_dump())
