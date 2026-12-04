from contextlib import asynccontextmanager
import inspect
import logging

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.answering.generation_budget import GenerationBudgetService
from app.answering.generation_orchestrator import (
    BudgetedGroundedGenerationOrchestrator,
    GenerationThinkingPolicy,
)
from app.answering.generation_pricing import SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01
from app.answering.qwen35_token_counter import Qwen35GenerationTokenCounter
from app.answering.siliconflow_generation import SiliconFlowGenerationProvider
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


logger = logging.getLogger(__name__)


async def _close_generation_provider(provider: object | None) -> None:
    if provider is None:
        return
    for method_name in ("aclose", "close"):
        closer = getattr(provider, method_name, None)
        if callable(closer):
            result = closer()
            if inspect.isawaitable(result):
                await result
            return


def create_app(
    settings: Settings | None = None,
    database: DatabaseHealthcheck | None = None,
) -> FastAPI:
    app_settings = settings or get_settings()
    app_database = database or SqlAlchemyDatabase(app_settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.database = app_database
        app.state.generation_orchestrator = None
        generation_provider: object | None = None
        if app_settings.generation_available:
            try:
                token_counter = Qwen35GenerationTokenCounter(app_settings.generation_tokenizer_artifact_dir)
                generation_provider = SiliconFlowGenerationProvider.from_settings(
                    app_settings,
                    SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
                )
                budget_service = GenerationBudgetService(
                    async_sessionmaker(app_database.engine, expire_on_commit=False),
                    app_settings,
                )
                app.state.generation_orchestrator = BudgetedGroundedGenerationOrchestrator(
                    generation_provider,
                    budget_service,
                    SILICONFLOW_QWEN35_A3B_PRICING_V2026_12_01,
                    app_settings,
                    token_counter=token_counter,
                    thinking_policy=GenerationThinkingPolicy(
                        model=app_settings.generation_model,
                        status="verified",
                        max_billable_output_tokens=app_settings.generation_max_output_tokens,
                    ),
                )
            except Exception:
                # Generation is optional; an unavailable local tokenizer must not affect retrieval.
                logger.warning("generation_component_initialization_failed")
                await _close_generation_provider(generation_provider)
                generation_provider = None
        try:
            yield
        finally:
            await _close_generation_provider(generation_provider)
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
