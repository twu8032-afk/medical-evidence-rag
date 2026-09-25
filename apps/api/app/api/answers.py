from fastapi import APIRouter, HTTPException, Request, status

from app.answering.service import answer_evidence
from app.api.evidence import _embedding_provider
from app.retrieval.service import EvidenceFilters, EvidenceSearchError
from app.schemas.answers import EvidenceAnswerRequest, EvidenceAnswerResponse


router = APIRouter(tags=["answers"])


@router.post("/answers", response_model=EvidenceAnswerResponse)
async def answer_with_published_evidence(
    payload: EvidenceAnswerRequest,
    request: Request,
) -> EvidenceAnswerResponse:
    try:
        return await answer_evidence(
            request.app.state.database.engine,
            payload.query,
            EvidenceFilters(
                payload.document_type,
                payload.organization,
                payload.version,
                payload.effective_date,
                payload.limit,
                payload.index_version_id,
            ),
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
