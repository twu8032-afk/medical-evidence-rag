"""HTTP endpoints for reproducible, non-clinical evaluation runs."""

from pathlib import Path
import subprocess
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.api.evidence import _embedding_provider
from app.core.config import REPOSITORY_ROOT
from app.db.models import EvaluationCaseResult, EvaluationRun
from app.evaluation.catalog import EvaluationDatasetError, load_fixture_dataset
from app.evaluation.service import EvaluationRunCommand, EvaluationRunError, run_evaluation
from app.registry.catalog import SourceRegistryError, load_source_registry
from app.registry.openfda_pilot import OpenFdaPilotAuthorizationError, load_openfda_embedding_authorization
from app.schemas.evaluations import (
    EvaluationCaseResultResponse,
    EvaluationRunDetailResponse,
    EvaluationRunRequest,
    EvaluationRunResponse,
)


router = APIRouter(tags=["evaluations"])


def _code_revision(start_path: Path | None = None) -> str | None:
    path = (start_path or Path(__file__)).resolve()
    repository_root = next((parent for parent in path.parents if (parent / ".git").exists()), None)
    if repository_root is None:
        return None
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=repository_root, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def _run_response(run: EvaluationRun) -> EvaluationRunResponse:
    return EvaluationRunResponse(
        id=run.id,
        dataset_name=run.dataset_name,
        dataset_version=run.dataset_version,
        dataset_scope=run.dataset_scope,
        strategy=run.strategy,
        index_version_id=run.index_version_id,
        status=run.status,
        case_count=run.case_count,
        retrieval_config=run.retrieval_config,
        model_configuration=run.model_config,
        dataset_governance=run.dataset_governance,
        code_revision=run.code_revision,
        summary_metrics=run.summary_metrics,
        started_at=run.started_at,
        finished_at=run.finished_at,
    )


async def _load_run(request: Request, run_id: UUID) -> EvaluationRun:
    session_factory = async_sessionmaker(request.app.state.database.engine, expire_on_commit=False)
    async with session_factory() as session:
        run = await session.get(EvaluationRun, run_id)
    if run is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evaluation run was not found.")
    return run


def _evaluation_embedding_provider(settings, dataset_name: str):
    """Apply the retry limit only when evaluating the authorized OpenFDA pilot."""
    max_retries = 0
    if dataset_name == "openfda-controlled-pilot":
        registry_entries = load_source_registry(
            settings.source_registry_manifest_path,
            registry_root=settings.source_registry_root,
        )
        authorization = load_openfda_embedding_authorization(
            settings.openfda_embedding_manifest_path,
            registry_entries,
            settings.source_registry_manifest_path,
            REPOSITORY_ROOT,
        )
        max_retries = authorization.max_retry_per_request
    return _embedding_provider(settings, max_retries=max_retries)


@router.post("/evaluations/runs", response_model=EvaluationRunResponse, status_code=status.HTTP_201_CREATED)
async def create_evaluation_run(payload: EvaluationRunRequest, request: Request) -> EvaluationRunResponse:
    try:
        dataset = load_fixture_dataset(payload.dataset_name, payload.dataset_version)
        return _run_response(
            await run_evaluation(
                request.app.state.database.engine,
                EvaluationRunCommand(
                    dataset=dataset,
                    strategy=payload.strategy,
                    limit=payload.limit,
                    index_version_id=payload.index_version_id,
                    code_revision=_code_revision(),
                    rrf_minimum_contributors=payload.rrf_minimum_contributors,
                ),
                _evaluation_embedding_provider(request.app.state.settings, payload.dataset_name)
                if payload.strategy in {"vector", "rrf"}
                else None,
            )
        )
    except (EvaluationDatasetError, EvaluationRunError, SourceRegistryError, OpenFdaPilotAuthorizationError) as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)) from error


@router.get("/evaluations/runs/{run_id}", response_model=EvaluationRunDetailResponse)
async def get_evaluation_run(run_id: UUID, request: Request) -> EvaluationRunDetailResponse:
    run = await _load_run(request, run_id)
    session_factory = async_sessionmaker(request.app.state.database.engine, expire_on_commit=False)
    async with session_factory() as session:
        results = list(
            await session.scalars(
                select(EvaluationCaseResult)
                .where(EvaluationCaseResult.evaluation_run_id == run.id)
                .order_by(EvaluationCaseResult.id)
            )
        )
    return EvaluationRunDetailResponse(
        **_run_response(run).model_dump(),
        results=[
            EvaluationCaseResultResponse(
                evaluation_case_id=result.evaluation_case_id,
                expected_status=result.expected_status,
                actual_status=result.actual_status,
                returned_citation_ids=result.returned_citation_ids,
                latency_ms=result.latency_ms,
                cost_microunits=result.cost_microunits,
                metrics=result.metrics,
                failure_reason=result.failure_reason,
            )
            for result in results
        ],
    )


@router.get("/evaluations/runs/{run_id}/report", response_class=PlainTextResponse)
async def get_evaluation_report(run_id: UUID, request: Request) -> PlainTextResponse:
    run = await _load_run(request, run_id)
    metrics = run.summary_metrics or {}
    lines = [
        f"# Evaluation Report: {run.dataset_name} {run.dataset_version}",
        "",
        f"- Scope: `{run.dataset_scope}`",
        f"- Strategy: `{run.strategy}`",
        f"- Status: `{run.status}`",
        f"- Cases: `{run.case_count}`",
        f"- Code revision: `{run.code_revision or 'unavailable'}`",
        f"- Annotation version: `{run.dataset_governance.get('annotation_version')}`",
        f"- Annotation protocol: `{run.dataset_governance.get('annotation_protocol_version')}`",
        f"- Not for clinical validation: `{run.dataset_governance.get('not_for_clinical_validation')}`",
        "",
        "## Metrics",
        "",
    ]
    for key in (
        "recall_at_k",
        "mrr",
        "ndcg_at_k",
        "citation_precision",
        "citation_coverage",
        "status_accuracy",
        "refusal_accuracy",
        "p50_latency_ms",
        "p95_latency_ms",
        "total_cost_microunits",
        "average_cost_microunits",
        "completed_case_count",
        "failed_case_count",
        "failure_rate",
    ):
        lines.append(f"- {key}: `{metrics.get(key)}`")
    source_snapshot = run.dataset_governance.get("source_snapshot")
    if source_snapshot is not None:
        lines.extend(["", "## Source Snapshot", "", f"```json\n{source_snapshot}\n```"])
    lines.extend(["", "## Limitations", ""])
    lines.extend(f"- {limitation}" for limitation in metrics.get("limitations", []))
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/markdown")
