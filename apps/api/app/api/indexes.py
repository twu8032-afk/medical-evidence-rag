from fastapi import APIRouter, HTTPException, Request, status

from app.core.config import Settings
from app.indexing.embedding import SiliconFlowEmbeddingProvider
from app.indexing.service import IndexBuildCommand, IndexBuildError, build_vector_index
from app.schemas.indexing import VectorIndexBuildRequest, VectorIndexBuildResponse


router = APIRouter(tags=["indexes"])


def _provider(settings: Settings) -> SiliconFlowEmbeddingProvider:
    if settings.embedding_provider != "siliconflow":
        raise IndexBuildError("embedding_provider_unsupported", "The configured embedding provider is not supported.")
    if not settings.embedding_api_key:
        raise IndexBuildError("embedding_not_configured", "Embedding API credentials are not configured.")
    return SiliconFlowEmbeddingProvider(
        api_base_url=settings.embedding_api_base_url,
        api_key=settings.embedding_api_key,
        model_name=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
        timeout_seconds=settings.embedding_timeout_seconds,
    )


@router.post("/indexes/vector", response_model=VectorIndexBuildResponse, status_code=status.HTTP_201_CREATED)
async def create_vector_index(payload: VectorIndexBuildRequest, request: Request) -> VectorIndexBuildResponse:
    settings = request.app.state.settings
    try:
        result = await build_vector_index(
            request.app.state.database.engine,
            IndexBuildCommand(payload.label, tuple(payload.document_version_ids) if payload.document_version_ids else None),
            _provider(settings),
            settings.embedding_batch_size,
            request.state.request_id,
        )
    except IndexBuildError as error:
        response_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if error.code in {"embedding_not_configured", "embedding_provider_unavailable"}
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=response_status, detail={"code": error.code, "message": error.detail}) from error
    return VectorIndexBuildResponse(**result.__dict__)
