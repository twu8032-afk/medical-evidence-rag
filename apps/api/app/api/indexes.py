from fastapi import APIRouter, HTTPException, Request, status

from app.core.config import REPOSITORY_ROOT, Settings
from app.indexing.embedding import SiliconFlowEmbeddingProvider
from app.indexing.service import IndexBuildCommand, IndexBuildError, build_vector_index
from app.registry.catalog import SourceRegistryError, load_source_registry
from app.registry.openfda_pilot import OpenFdaPilotAuthorizationError, load_openfda_embedding_authorization
from app.schemas.indexing import VectorIndexBuildRequest, VectorIndexBuildResponse


router = APIRouter(tags=["indexes"])


def _provider(settings: Settings, max_retries: int = 0) -> SiliconFlowEmbeddingProvider:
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
        max_retries=max_retries,
    )


def _openfda_embedding_authorization(settings: Settings):
    entries = load_source_registry(
        settings.source_registry_manifest_path,
        registry_root=settings.source_registry_root,
    )
    return load_openfda_embedding_authorization(
        settings.openfda_embedding_manifest_path,
        entries,
        settings.source_registry_manifest_path,
        REPOSITORY_ROOT,
    )


@router.post("/indexes/vector", response_model=VectorIndexBuildResponse, status_code=status.HTTP_201_CREATED)
async def create_vector_index(payload: VectorIndexBuildRequest, request: Request) -> VectorIndexBuildResponse:
    settings = request.app.state.settings
    try:
        authorization = _openfda_embedding_authorization(settings)
        provider = _provider(settings, authorization.max_retry_per_request)
        result = await build_vector_index(
            request.app.state.database.engine,
            IndexBuildCommand(payload.label, tuple(payload.document_version_ids) if payload.document_version_ids else None),
            provider,
            settings.embedding_batch_size,
            request.state.request_id,
            authorization,
        )
    except (IndexBuildError, SourceRegistryError, OpenFdaPilotAuthorizationError) as error:
        if not isinstance(error, IndexBuildError):
            error = IndexBuildError("embedding_authorization_invalid", str(error))
        response_status = (
            status.HTTP_503_SERVICE_UNAVAILABLE
            if error.code in {"embedding_not_configured", "embedding_provider_unavailable"}
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(status_code=response_status, detail={"code": error.code, "message": error.detail}) from error
    return VectorIndexBuildResponse(**result.__dict__)
