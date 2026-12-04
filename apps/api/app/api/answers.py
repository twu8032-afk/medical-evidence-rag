from fastapi import APIRouter, HTTPException, Request, status

from app.answering.generation_orchestrator import BudgetedGenerationError, BudgetedGroundedGenerationOrchestrator
from app.answering.generator import GenerationError
from app.answering.generation_validator import GenerationValidationError
from app.answering.service import answer_evidence, generate_evidence
from app.api.evidence import _embedding_provider
from app.retrieval.service import EvidenceFilters, EvidenceSearchError
from app.schemas.answers import EvidenceAnswerRequest, EvidenceAnswerResponse
from app.schemas.generation import GenerationResponse


router = APIRouter(tags=["answers"])


def _filters(payload: EvidenceAnswerRequest) -> EvidenceFilters:
    return EvidenceFilters(
        payload.document_type,
        payload.organization,
        payload.version,
        payload.effective_date,
        payload.limit,
        payload.index_version_id,
    )


def _generation_orchestrator(request: Request) -> BudgetedGroundedGenerationOrchestrator:
    if not request.app.state.settings.generation_available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "generation_unavailable", "message": "Generation is unavailable."},
        )
    orchestrator = getattr(request.app.state, "generation_orchestrator", None)
    if orchestrator is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "generation_unavailable", "message": "Generation is unavailable."},
        )
    return orchestrator


@router.post("/answers", response_model=EvidenceAnswerResponse)
async def answer_with_published_evidence(
    payload: EvidenceAnswerRequest,
    request: Request,
) -> EvidenceAnswerResponse:
    try:
        return await answer_evidence(
            request.app.state.database.engine,
            payload.query,
            _filters(payload),
            request.state.request_id,
            payload.strategy,
            _embedding_provider(request.app.state.settings) if payload.strategy == "vector" else None,
            vector_min_similarity=request.app.state.settings.vector_min_similarity,
        )
    except EvidenceSearchError as error:
        response_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if error.code in {"embedding_not_configured", "embedding_provider_unavailable"}
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=response_status, detail={"code": error.code, "message": error.detail}) from error


@router.post("/answers/generate", response_model=GenerationResponse)
async def generate_with_published_evidence(
    payload: EvidenceAnswerRequest,
    request: Request,
) -> GenerationResponse:
    orchestrator = _generation_orchestrator(request)
    try:
        return await generate_evidence(
            request.app.state.database.engine,
            payload.query,
            _filters(payload),
            request.state.request_id,
            orchestrator,
            payload.strategy,
            _embedding_provider(request.app.state.settings) if payload.strategy == "vector" else None,
            vector_min_similarity=request.app.state.settings.vector_min_similarity,
        )
    except EvidenceSearchError as error:
        response_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if error.code in {"embedding_not_configured", "embedding_provider_unavailable"}
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=response_status, detail={"code": error.code, "message": error.detail}) from error
    except (BudgetedGenerationError, GenerationError, GenerationValidationError) as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": error.code, "message": "Generation could not produce a verified response."},
        ) from error
