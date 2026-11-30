from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.answers import router as answers_router
from app.api.clinical_trials import router as clinical_trials_router
from app.api.documents import router as documents_router
from app.api.evidence import router as evidence_router
from app.api.evaluations import router as evaluations_router
from app.api.health import router as health_router
from app.api.indexes import router as indexes_router
from app.core.config import Settings, get_settings
from app.core.request_id import RequestIdMiddleware
from app.db.database import DatabaseHealthcheck, SqlAlchemyDatabase


def create_app(
    settings: Settings | None = None,
    database: DatabaseHealthcheck | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    app_database = database or SqlAlchemyDatabase(app_settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.database = app_database
        try:
            yield
        finally:
            await app_database.dispose()

    app = FastAPI(title="Medical Evidence Retrieval API", lifespan=lifespan)
    app.state.settings = app_settings
    app.add_middleware(RequestIdMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.api_cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Request-ID", "Cache-Control", "Pragma"],
    )
    app.include_router(health_router)
    app.include_router(health_router, prefix="/api", include_in_schema=False)
    app.include_router(documents_router, prefix="/api")
    app.include_router(clinical_trials_router, prefix="/api")
    app.include_router(answers_router, prefix="/api")
    app.include_router(evidence_router, prefix="/api")
    app.include_router(evaluations_router, prefix="/api")
    app.include_router(indexes_router, prefix="/api")
    return app


app = create_app()
