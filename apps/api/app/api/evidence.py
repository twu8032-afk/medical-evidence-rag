from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.db.models import DocumentType
from app.retrieval.service import EvidenceFilters, get_citation, search_evidence
from app.schemas.evidence import CitationResponse, EvidenceSearchResponse


router = APIRouter(tags=["evidence"])


@router.get("/evidence/search", response_model=EvidenceSearchResponse)
async def search_published_evidence(
    request: Request,
    query: str = Query(min_length=2, max_length=500),
    document_type: DocumentType | None = None,
    organization: str | None = Query(default=None, min_length=1, max_length=300),
    version: str | None = Query(default=None, min_length=1, max_length=100),
    effective_date: date | None = None,
    limit: int = Query(default=10, ge=1, le=20),
) -> EvidenceSearchResponse:
    return await search_evidence(
        request.app.state.database.engine,
        query,
        EvidenceFilters(document_type, organization, version, effective_date, limit),
        request.state.request_id,
    )


@router.get("/citations/{citation_id}", response_model=CitationResponse)
async def get_published_citation(citation_id: str, request: Request) -> CitationResponse:
    citation = await get_citation(request.app.state.database.engine, citation_id)
    if citation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Published citation was not found.")
    return citation
