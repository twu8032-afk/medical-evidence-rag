from app.evaluation.metrics import (
    aggregate_metrics,
    citation_coverage,
    citation_precision,
    ndcg_at_k,
    recall_at_k,
    reciprocal_rank,
)


def test_rank_metrics_calculate_from_graded_citation_ids():
    returned = ["CIT-low", "CIT-high", "CIT-extra"]
    relevant = {"CIT-high", "CIT-low"}
    grades = {"CIT-high": 3, "CIT-low": 1}

    assert recall_at_k(returned, relevant, 2) == 1.0
    assert reciprocal_rank(returned, relevant) == 1.0
    assert ndcg_at_k(returned, grades, 2) < 1.0
    assert citation_precision(returned, relevant) == 2 / 3
    assert citation_coverage(returned, relevant) == 1.0


def test_rank_metrics_skip_no_evidence_cases_and_aggregate_refusal_accuracy():
    assert recall_at_k([], set(), 10) is None
    assert reciprocal_rank([], set()) is None
    assert ndcg_at_k([], {}, 10) is None
    assert citation_coverage([], set()) is None
    assert citation_precision([], set()) == 1.0

    summary = aggregate_metrics(
        [
            {"status_correct": True, "is_refusal_case": True, "latency_ms": 5, "cost_microunits": 0},
            {"status_correct": False, "is_refusal_case": False, "latency_ms": 15, "cost_microunits": 2},
        ]
    )

    assert summary["status_accuracy"] == 0.5
    assert summary["refusal_accuracy"] == 1.0
    assert summary["p50_latency_ms"] == 10.0
    assert summary["p95_latency_ms"] == 14.5
    assert summary["total_cost_microunits"] == 2


def test_aggregate_metrics_reports_failed_retrieval_cases_separately():
    summary = aggregate_metrics(
        [
            {
                "status_correct": False,
                "is_refusal_case": False,
                "execution_status": "failed",
                "failure_code": "embedding_provider_unavailable",
                "latency_ms": 30_000,
                "cost_microunits": 0,
            },
            {
                "status_correct": True,
                "is_refusal_case": True,
                "execution_status": "succeeded",
                "failure_code": None,
                "latency_ms": 5,
                "cost_microunits": 0,
            },
        ]
    )

    assert summary["completed_case_count"] == 1
    assert summary["failed_case_count"] == 1
    assert summary["failure_rate"] == 0.5
    assert summary["status_accuracy"] == 1.0


def test_aggregate_metrics_treats_unclassified_failures_as_failed_cases():
    summary = aggregate_metrics(
        [
            {
                "status_correct": False,
                "is_refusal_case": False,
                "execution_status": "failed",
                "failure_code": "RuntimeError",
                "latency_ms": 12,
                "cost_microunits": 0,
            }
        ]
    )

    assert summary["completed_case_count"] == 0
    assert summary["failed_case_count"] == 1
    assert summary["status_accuracy"] is None
