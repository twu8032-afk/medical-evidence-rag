from datetime import date
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.core.config import Settings
from app.db.models import DocumentType, RetrievalStrategy
from app.indexing.embedding import SiliconFlowEmbeddingProvider
from app.retrieval.service import EvidenceFilters, EvidenceSearchError, get_citation, search_evidence
from app.schemas.evidence import CitationResponse, EvidenceSearchResponse


router = APIRouter(tags=["evidence"])


def _embedding_provider(settings: Settings, max_retries: int = 0) -> SiliconFlowEmbeddingProvider:
    if settings.embedding_provider != "siliconflow":
        raise EvidenceSearchError("embedding_provider_unsupported", "The configured embedding provider is not supported.")
    if not settings.embedding_api_key:
        raise EvidenceSearchError("embedding_not_configured", "Embedding API credentials are not configured.")
    return SiliconFlowEmbeddingProvider(
        api_base_url=settings.embedding_api_base_url,
        api_key=settings.embedding_api_key,
        model_name=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
        timeout_seconds=settings.embedding_timeout_seconds,
        max_retries=max_retries,
    )


@router.get("/evidence/search", response_model=EvidenceSearchResponse)
async def search_published_evidence(
    request: Request,
    query: str = Query(min_length=2, max_length=500),
    document_type: DocumentType | None = None,
    organization: str | None = Query(default=None, min_length=1, max_length=300),
    version: str | None = Query(default=None, min_length=1, max_length=100),
    effective_date: date | None = None,
    limit: int = Query(default=10, ge=1, le=20),
    strategy: RetrievalStrategy = RetrievalStrategy.KEYWORD,
    index_version_id: UUID | None = None,
) -> EvidenceSearchResponse:
    try:
        return await search_evidence(
            request.app.state.database.engine,
            query,
            EvidenceFilters(document_type, organization, version, effective_date, limit, index_version_id),
            request.state.request_id,
            strategy,
            _embedding_provider(request.app.state.settings) if strategy == RetrievalStrategy.VECTOR else None,
            vector_min_similarity=request.app.state.settings.vector_min_similarity,
        )
    except EvidenceSearchError as error:
        response_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if error.code in {"embedding_not_configured", "embedding_provider_unavailable"}
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=response_status, detail={"code": error.code, "message": error.detail}) from error


@router.get("/citations/{citation_id}", response_model=CitationResponse)
async def get_published_citation(citation_id: str, request: Request) -> CitationResponse:
    citation = await get_citation(request.app.state.database.engine, citation_id)
    if citation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Published citation was not found.")
    return citation
