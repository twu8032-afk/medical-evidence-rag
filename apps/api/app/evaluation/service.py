"""Execute a frozen evaluation dataset without recording user query audits."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timezone
import json
from time import perf_counter
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.answering.service import MODEL_CONFIG, _has_multiple_versions, _has_version_comparison_request, answer_evidence, classify_scope
from app.db.models import (
    AnswerStatus,
    Chunk,
    DocumentVersion,
    DocumentVersionStatus,
    EvaluationCase,
    EvaluationCaseResult,
    EvaluationRun,
    Section,
)
from app.evaluation.catalog import EvaluationDataset, EvaluationDatasetCase
from app.evaluation.metrics import (
    aggregate_metrics,
    citation_coverage,
    citation_precision,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
)
from app.evaluation.rrf import reciprocal_rank_fusion, reciprocal_rank_fusion_diagnostics
from app.indexing.embedding import EmbeddingProvider
from app.retrieval.service import EvidenceFilters, search_evidence
from app.db.models import DocumentType, RetrievalStrategy


class EvaluationRunError(ValueError):
    """Raised when a frozen dataset cannot be bound to published evidence."""


@dataclass(frozen=True)
class EvaluationRunCommand:
    dataset: EvaluationDataset
    strategy: RetrievalStrategy | str
    limit: int = 10
    index_version_id: UUID | None = None
    code_revision: str | None = None
    rrf_minimum_contributors: int = 2


def _dataset_governance(dataset: EvaluationDataset) -> dict[str, object]:
    return {
        "annotation_version": dataset.annotation_version,
        "annotation_protocol_version": dataset.annotation_protocol_version,
        "not_for_clinical_validation": dataset.not_for_clinical_validation,
        "source_snapshot": dataset.source_snapshot,
        "quality_gate": dataset.quality_gate,
    }


def _selector_key(selector: dict[str, object]) -> tuple[str, str, str]:
    version = str(selector["version"])
    section = str(selector["section"])
    if "page" in selector:
        return version, section, f"page:{selector['page']}"
    return version, section, f"locator:{json.dumps(selector['source_locator'], sort_keys=True)}"


async def _citation_mapping(engine: AsyncEngine, dataset: EvaluationDataset) -> dict[tuple[str, str, str], str]:
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(DocumentVersion.version_label, Section.heading, Chunk.page_start, Chunk.source_locator, Chunk.citation_id)
                .join(Section, Chunk.section_id == Section.id)
                .where(
                    DocumentVersion.id == Chunk.document_version_id,
                    DocumentVersion.status == DocumentVersionStatus.PUBLISHED,
                )
            )
        ).all()
    mapping: dict[tuple[str, str, str], str] = {}
    for version, heading, page, source_locator, citation_id in rows:
        if page is not None:
            mapping[(version, heading, f"page:{page}")] = citation_id
        if source_locator:
            mapping[(version, heading, f"locator:{json.dumps(source_locator, sort_keys=True)}")] = citation_id
    return mapping


def _case_evidence(
    case: EvaluationDatasetCase, mapping: dict[tuple[str, str, str], str]
) -> tuple[list[str], dict[str, int]]:
    citation_ids: list[str] = []
    grades: dict[str, int] = {}
    for selector in case.evidence_selectors:
        key = _selector_key(selector)
        citation_id = mapping.get(key)
        if citation_id is None:
            raise EvaluationRunError(f"Published evidence cannot satisfy selector {key!r}.")
        citation_ids.append(citation_id)
        grades[citation_id] = int(selector["grade"])
    return citation_ids, grades


def _filters(payload: dict[str, object], limit: int, index_version_id: UUID | None) -> EvidenceFilters:
    raw_type = payload.get("document_type")
    raw_effective_date = payload.get("effective_date")
    effective_date = date.fromisoformat(raw_effective_date) if isinstance(raw_effective_date, str) else None
    return EvidenceFilters(
        document_type=DocumentType(raw_type) if isinstance(raw_type, str) else None,
        organization=str(payload["organization"]) if "organization" in payload else None,
        version=str(payload["version"]) if "version" in payload else None,
        effective_date=effective_date,
        limit=limit,
        index_version_id=index_version_id,
    )


def _case_metrics(
    expected_status: AnswerStatus,
    actual_status: AnswerStatus,
    returned_citation_ids: list[str],
    acceptable_citation_ids: list[str],
    relevance_grades: dict[str, int],
    latency_ms: int,
    cost_microunits: int,
    k: int,
    failure_code: str | None = None,
    retrieval_diagnostics: dict[str, object] | None = None,
) -> dict[str, object]:
    relevant = set(acceptable_citation_ids)
    is_refusal = expected_status in {AnswerStatus.INSUFFICIENT_EVIDENCE, AnswerStatus.OUT_OF_SCOPE}
    rank_metrics = {} if is_refusal else {
        "recall_at_k": recall_at_k(returned_citation_ids, relevant, k),
        "reciprocal_rank": reciprocal_rank(returned_citation_ids, relevant),
        "ndcg_at_k": ndcg_at_k(returned_citation_ids, relevance_grades, k),
        "citation_precision": citation_precision(returned_citation_ids, relevant),
        "citation_coverage": citation_coverage(returned_citation_ids, relevant),
    }
    metrics = {
        "status_correct": actual_status == expected_status,
        "is_refusal_case": is_refusal,
        "execution_status": "failed" if failure_code else "succeeded",
        "failure_code": failure_code,
        "latency_ms": latency_ms,
        "cost_microunits": cost_microunits,
        **rank_metrics,
    }
    if retrieval_diagnostics is not None:
        metrics["retrieval_diagnostics"] = retrieval_diagnostics
    return metrics


async def run_evaluation(
    engine: AsyncEngine,
    command: EvaluationRunCommand,
    embedding_provider: EmbeddingProvider | None = None,
) -> EvaluationRun:
    """Run one immutable dataset and persist its inputs, outcomes, and metrics."""
    if command.strategy not in {*RetrievalStrategy, "rrf"}:
        raise EvaluationRunError("Evaluation strategy must be keyword, vector, or rrf.")
    if command.limit < 1 or command.limit > 20:
        raise EvaluationRunError("Evaluation limit must be between 1 and 20.")
    if command.rrf_minimum_contributors < 1:
        raise EvaluationRunError("RRF minimum contributors must be positive.")
    if command.strategy != "rrf" and command.rrf_minimum_contributors != 2:
        raise EvaluationRunError("RRF minimum contributors only applies to RRF evaluation.")
    mapping = await _citation_mapping(engine, command.dataset)
    case_evidence = {case.question: _case_evidence(case, mapping) for case in command.dataset.cases}
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    run = EvaluationRun(
        dataset_name=command.dataset.name,
        dataset_version=command.dataset.version,
        dataset_scope=command.dataset.scope,
        strategy=command.strategy.value if isinstance(command.strategy, RetrievalStrategy) else command.strategy,
        index_version_id=command.index_version_id,
        retrieval_config={
            "limit": command.limit,
            "record_user_audits": False,
            **(
                {
                    "strategy": "rrf-keyword-vector-v1",
                    "rrf_k": 60,
                    "minimum_contributors": command.rrf_minimum_contributors,
                }
                if command.strategy == "rrf"
                else {"strategy": "keyword-structured-field-pruning-v2"}
                if command.strategy == RetrievalStrategy.KEYWORD
                else {"strategy": "vector-exact-cosine-v1"}
            ),
        },
        model_config=MODEL_CONFIG,
        dataset_governance=_dataset_governance(command.dataset),
        code_revision=command.code_revision,
        status="running",
        case_count=len(command.dataset.cases),
        summary_metrics=None,
    )
    async with session_factory.begin() as session:
        session.add(run)
        for dataset_case in command.dataset.cases:
            acceptable_ids, grades = case_evidence[dataset_case.question]
            persisted_case = await session.scalar(
                select(EvaluationCase).where(
                    EvaluationCase.dataset_name == command.dataset.name,
                    EvaluationCase.dataset_version == command.dataset.version,
                    EvaluationCase.question == dataset_case.question,
                )
            )
            if persisted_case is None:
                session.add(
                    EvaluationCase(
                    dataset_name=command.dataset.name,
                    dataset_version=command.dataset.version,
                    dataset_scope=command.dataset.scope,
                    category=dataset_case.category,
                    question=dataset_case.question,
                    expected_status=dataset_case.expected_status,
                    expected_answer=dataset_case.expected_answer,
                    acceptable_citation_ids=acceptable_ids,
                    relevance_grades=grades,
                    filters=dataset_case.filters,
                    annotation_version=command.dataset.annotation_version,
                    notes=dataset_case.notes,
                    annotator_id=dataset_case.annotator_id,
                    reviewer_id=dataset_case.reviewer_id,
                    reviewed_on=dataset_case.reviewed_on,
                    review_status=dataset_case.review_status,
                    )
                )

    case_metrics: list[dict[str, object]] = []
    category_metrics: dict[str, list[dict[str, object]]] = defaultdict(list)
    selected_index_version_ids: set[UUID] = set()
    async with session_factory() as session:
        persisted_cases = list(
            await session.scalars(
                select(EvaluationCase).where(
                    EvaluationCase.dataset_name == command.dataset.name,
                    EvaluationCase.dataset_version == command.dataset.version,
                )
            )
        )
    persisted_by_question = {case.question: case for case in persisted_cases}

    for dataset_case in command.dataset.cases:
        persisted_case = persisted_by_question[dataset_case.question]
        started_at = perf_counter()
        retrieval_diagnostics: dict[str, object] | None = None
        try:
            filters = _filters(dataset_case.filters, command.limit, command.index_version_id)
            if command.strategy == "rrf":
                if embedding_provider is None:
                    raise EvaluationRunError("RRF evaluation requires an embedding provider and published vector index.")
                if classify_scope(dataset_case.question).is_out_of_scope:
                    returned_citation_ids = []
                    actual_status = AnswerStatus.OUT_OF_SCOPE
                else:
                    keyword = await search_evidence(
                        engine,
                        dataset_case.question,
                        filters,
                        f"evaluation-{run.id}-{uuid4()}",
                        RetrievalStrategy.KEYWORD,
                        record_audit=False,
                    )
                    vector = await search_evidence(
                        engine,
                        dataset_case.question,
                        filters,
                        f"evaluation-{run.id}-{uuid4()}",
                        RetrievalStrategy.VECTOR,
                        embedding_provider,
                        record_audit=False,
                        include_diagnostics=True,
                    )
                    selected_index_version_ids.update(vector.index_version_ids)
                    retrieval_diagnostics = {
                        "keyword": {"returned_count": len(keyword.results)},
                        "vector": vector.retrieval_config.get("diagnostics", {}),
                        "rrf": reciprocal_rank_fusion_diagnostics(
                            {"keyword": keyword.results, "vector": vector.results},
                            minimum_contributors=command.rrf_minimum_contributors,
                        ),
                    }
                    fused = reciprocal_rank_fusion(
                        {"keyword": keyword.results, "vector": vector.results},
                        minimum_contributors=command.rrf_minimum_contributors,
                    )[: command.limit]
                    fused_results = [item.result for item in fused]
                    returned_citation_ids = [result.citation_id for result in fused_results]
                    actual_status = (
                        AnswerStatus.INSUFFICIENT_EVIDENCE
                        if not fused_results
                        else AnswerStatus.CONFLICTING_SOURCES
                        if _has_version_comparison_request(dataset_case.question) and _has_multiple_versions(fused_results)
                        else AnswerStatus.ANSWERED
                    )
            else:
                answer = await answer_evidence(
                    engine,
                    dataset_case.question,
                    filters,
                    f"evaluation-{run.id}-{uuid4()}",
                    command.strategy,
                    embedding_provider,
                    record_audit=False,
                    include_diagnostics=True,
                )
                if command.strategy == RetrievalStrategy.VECTOR:
                    selected_index_version_ids.update(answer.index_version_ids)
                    retrieval_diagnostics = answer.retrieval_config.get("diagnostics")
                returned_citation_ids = [result.citation_id for result in answer.results]
                actual_status = answer.status
            failure_reason = None
            failure_code = None
            cost_microunits = 0
        except Exception as error:  # Persist failures as evaluable run evidence.
            returned_citation_ids = []
            actual_status = AnswerStatus.INSUFFICIENT_EVIDENCE
            failure_reason = f"{type(error).__name__}: {error}"
            failure_code = getattr(error, "code", None) or type(error).__name__
            cost_microunits = 0
        latency_ms = int((perf_counter() - started_at) * 1000)
        metrics = _case_metrics(
            persisted_case.expected_status,
            actual_status,
            returned_citation_ids,
            persisted_case.acceptable_citation_ids,
            persisted_case.relevance_grades,
            latency_ms,
            cost_microunits,
            command.limit,
            failure_code,
            retrieval_diagnostics,
        )
        case_metrics.append(metrics)
        category_metrics[persisted_case.category].append(metrics)
        async with session_factory.begin() as session:
            session.add(
                EvaluationCaseResult(
                    evaluation_run_id=run.id,
                    evaluation_case_id=persisted_case.id,
                    expected_status=persisted_case.expected_status,
                    actual_status=actual_status,
                    returned_citation_ids=returned_citation_ids,
                    latency_ms=latency_ms,
                    cost_microunits=cost_microunits,
                    metrics=metrics,
                    failure_reason=failure_reason,
                )
            )

    summary = aggregate_metrics(case_metrics)
    summary["by_category"] = {category: aggregate_metrics(metrics) for category, metrics in category_metrics.items()}
    summary["limitations"] = [
        "This evaluation is not clinical validation and must not be used for diagnosis, treatment, or efficacy claims.",
        "Cross-encoder reranking and Chinese full-text search are not evaluated in this baseline.",
    ]
    if command.dataset.scope == "demo-baseline":
        summary["limitations"].insert(0, "This run uses fictional demo fixtures and is not clinical validation.")
    async with session_factory.begin() as session:
        persisted_run = await session.get(EvaluationRun, run.id)
        assert persisted_run is not None
        if len(selected_index_version_ids) == 1:
            persisted_run.index_version_id = next(iter(selected_index_version_ids))
        persisted_run.status = "succeeded"
        persisted_run.summary_metrics = summary
        persisted_run.finished_at = datetime.now(timezone.utc)
    async with session_factory() as session:
        completed_run = await session.get(EvaluationRun, run.id)
        assert completed_run is not None
        return completed_run
