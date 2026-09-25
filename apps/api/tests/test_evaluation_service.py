from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.db.models import AnswerStatus, EvaluationCaseResult, EvaluationRun, QueryAudit, RetrievalStrategy
from app.evaluation.catalog import load_fixture_dataset
from app.evaluation.service import EvaluationRunCommand, EvaluationRunError, _selector_key, run_evaluation
from app.indexing.service import IndexBuildCommand, build_vector_index
from app.ingestion.service import import_markdown_document
from test_document_import_service import import_command
from test_vector_index_service import FakeEmbeddingProvider


def test_structured_source_selector_uses_stable_locator_key():
    selector = {
        "version": "2014-02-07",
        "section": "Conditions",
        "source_locator": {"module": "conditionsModule", "field": "conditions"},
    }

    assert _selector_key(selector) == (
        "2014-02-07",
        "Conditions",
        'locator:{"field": "conditions", "module": "conditionsModule"}',
    )


def test_rrf_diagnostics_are_persisted_in_case_metrics_shape():
    diagnostics = {
        "keyword": {"returned_count": 2},
        "vector": {"candidate_count_before_threshold": 264, "candidate_count_after_threshold": 0},
        "rrf": {"minimum_contributors": 2, "filtered_by_consensus": {}},
    }

    from app.evaluation.service import _case_metrics

    metrics = _case_metrics(
        AnswerStatus.ANSWERED,
        AnswerStatus.INSUFFICIENT_EVIDENCE,
        [],
        ["CIT-expected"],
        {"CIT-expected": 3},
        10,
        0,
        10,
        retrieval_diagnostics=diagnostics,
    )

    assert metrics["retrieval_diagnostics"] == diagnostics


@pytest.mark.asyncio
async def test_evaluation_run_persists_reproducible_results_without_query_audits(database_engine: AsyncEngine):
    await import_markdown_document(database_engine, import_command("2023.06.md", "2023.06", date(2023, 6, 1)))
    await import_markdown_document(database_engine, import_command("2024.03.md", "2024.03", date(2024, 3, 1)))

    run = await run_evaluation(
        database_engine,
        EvaluationRunCommand(load_fixture_dataset("demo-baseline", "v1"), RetrievalStrategy.KEYWORD, code_revision="test"),
    )

    assert run.status == "succeeded"
    assert run.case_count == 6
    assert run.summary_metrics is not None
    assert run.summary_metrics["case_count"] == 6
    assert run.summary_metrics["limitations"]
    assert run.summary_metrics["by_category"]["out_of_scope"]["refusal_accuracy"] == 1.0
    assert run.retrieval_config == {
        "limit": 10,
        "record_user_audits": False,
        "strategy": "keyword-structured-field-pruning-v2",
    }
    assert run.dataset_governance == {
        "annotation_version": "demo-baseline-v1",
        "annotation_protocol_version": None,
        "not_for_clinical_validation": True,
        "source_snapshot": None,
        "quality_gate": None,
    }

    session_factory = async_sessionmaker(database_engine)
    async with session_factory() as session:
        result_count = await session.scalar(
            select(func.count()).select_from(EvaluationCaseResult).where(EvaluationCaseResult.evaluation_run_id == run.id)
        )
        audit_count = await session.scalar(select(func.count()).select_from(QueryAudit))
        persisted_run = await session.get(EvaluationRun, run.id)

    assert result_count == 6
    assert audit_count == 0
    assert persisted_run is not None
    assert persisted_run.dataset_scope == "demo-baseline"


@pytest.mark.asyncio
async def test_rrf_evaluation_uses_published_vector_snapshot_without_user_audits(database_engine: AsyncEngine):
    first = await import_markdown_document(database_engine, import_command("2023.06.md", "2023.06", date(2023, 6, 1)))
    second = await import_markdown_document(database_engine, import_command("2024.03.md", "2024.03", date(2024, 3, 1)))
    provider = FakeEmbeddingProvider()
    index = await build_vector_index(
        database_engine,
        IndexBuildCommand("evaluation-rrf-snapshot", (first.document_version_id, second.document_version_id)),
        provider,
        2,
        "evaluation-rrf-index",
    )

    run = await run_evaluation(
        database_engine,
        EvaluationRunCommand(
            load_fixture_dataset("demo-baseline", "v1"),
            "rrf",
            index_version_id=index.index_version_id,
        ),
        provider,
    )

    assert run.status == "succeeded"
    assert run.strategy == "rrf"
    assert run.index_version_id == index.index_version_id
    assert run.retrieval_config == {
        "limit": 10,
        "record_user_audits": False,
        "strategy": "rrf-keyword-vector-v1",
        "rrf_k": 60,
        "minimum_contributors": 2,
    }
    session_factory = async_sessionmaker(database_engine)
    async with session_factory() as session:
        audit_count = await session.scalar(select(func.count()).select_from(QueryAudit))
        results = list(
            await session.scalars(
                select(EvaluationCaseResult).where(EvaluationCaseResult.evaluation_run_id == run.id)
            )
        )

    assert audit_count == 0
    assert any(
        result.expected_status == AnswerStatus.OUT_OF_SCOPE
        and result.actual_status == AnswerStatus.OUT_OF_SCOPE
        and result.returned_citation_ids == []
        for result in results
    )


@pytest.mark.asyncio
async def test_rrf_evaluation_can_run_single_contributor_experiment(database_engine: AsyncEngine):
    first = await import_markdown_document(database_engine, import_command("2023.06.md", "2023.06", date(2023, 6, 1)))
    second = await import_markdown_document(database_engine, import_command("2024.03.md", "2024.03", date(2024, 3, 1)))
    provider = FakeEmbeddingProvider()
    index = await build_vector_index(
        database_engine,
        IndexBuildCommand("evaluation-rrf-single-contributor", (first.document_version_id, second.document_version_id)),
        provider,
        2,
        "evaluation-rrf-single-contributor-index",
    )

    run = await run_evaluation(
        database_engine,
        EvaluationRunCommand(
            load_fixture_dataset("demo-baseline", "v1"),
            "rrf",
            index_version_id=index.index_version_id,
            rrf_minimum_contributors=1,
        ),
        provider,
    )

    assert run.status == "succeeded"
    assert run.retrieval_config["minimum_contributors"] == 1


@pytest.mark.asyncio
async def test_non_rrf_evaluation_rejects_experiment_parameter(database_engine: AsyncEngine):
    with pytest.raises(EvaluationRunError, match="only applies to RRF"):
        await run_evaluation(
            database_engine,
            EvaluationRunCommand(
                load_fixture_dataset("demo-baseline", "v1"),
                RetrievalStrategy.KEYWORD,
                rrf_minimum_contributors=1,
            ),
        )
