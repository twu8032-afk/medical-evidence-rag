"""Transparent metrics for ranked, citation-bound evaluation cases."""

from collections.abc import Iterable
from math import log2
from statistics import median


def _ranked_unique(citation_ids: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(citation_ids))


def recall_at_k(returned_citation_ids: Iterable[str], relevant_citation_ids: set[str], k: int) -> float | None:
    if not relevant_citation_ids:
        return None
    return len(set(_ranked_unique(returned_citation_ids)[:k]).intersection(relevant_citation_ids)) / len(relevant_citation_ids)


def reciprocal_rank(returned_citation_ids: Iterable[str], relevant_citation_ids: set[str]) -> float | None:
    if not relevant_citation_ids:
        return None
    for rank, citation_id in enumerate(_ranked_unique(returned_citation_ids), start=1):
        if citation_id in relevant_citation_ids:
            return 1 / rank
    return 0.0


def ndcg_at_k(returned_citation_ids: Iterable[str], relevance_grades: dict[str, int], k: int) -> float | None:
    if not relevance_grades:
        return None
    ranked = _ranked_unique(returned_citation_ids)[:k]
    dcg = sum((2**relevance_grades.get(citation_id, 0) - 1) / log2(rank + 1) for rank, citation_id in enumerate(ranked, 1))
    ideal_grades = sorted(relevance_grades.values(), reverse=True)[:k]
    ideal_dcg = sum((2**grade - 1) / log2(rank + 1) for rank, grade in enumerate(ideal_grades, 1))
    return dcg / ideal_dcg if ideal_dcg else 0.0


def citation_precision(returned_citation_ids: Iterable[str], relevant_citation_ids: set[str]) -> float | None:
    returned = _ranked_unique(returned_citation_ids)
    if not returned:
        return 1.0 if not relevant_citation_ids else 0.0
    return len(set(returned).intersection(relevant_citation_ids)) / len(returned)


def citation_coverage(returned_citation_ids: Iterable[str], relevant_citation_ids: set[str]) -> float | None:
    if not relevant_citation_ids:
        return None
    return len(set(_ranked_unique(returned_citation_ids)).intersection(relevant_citation_ids)) / len(relevant_citation_ids)


def percentile(values: Iterable[int], percentile_value: int) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    index = (len(ordered) - 1) * percentile_value / 100
    lower = int(index)
    upper = min(lower + 1, len(ordered) - 1)
    if lower == upper:
        return float(ordered[lower])
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (index - lower)


def aggregate_metrics(case_metrics: Iterable[dict[str, object]]) -> dict[str, object]:
    metrics = list(case_metrics)
    completed_metrics = [metric for metric in metrics if metric.get("execution_status") != "failed"]

    def average(key: str) -> float | None:
        values = [float(metric[key]) for metric in completed_metrics if metric.get(key) is not None]
        return sum(values) / len(values) if values else None

    statuses = [bool(metric["status_correct"]) for metric in completed_metrics]
    failed_cases = [metric for metric in metrics if metric.get("execution_status") == "failed"]
    refusal_metrics = [metric for metric in completed_metrics if metric.get("is_refusal_case")]
    refusal_values = [bool(metric["status_correct"]) for metric in refusal_metrics]
    latency_values = [int(metric["latency_ms"]) for metric in metrics if metric.get("latency_ms") is not None]
    cost_values = [int(metric["cost_microunits"]) for metric in metrics if metric.get("cost_microunits") is not None]
    return {
        "case_count": len(metrics),
        "completed_case_count": len(metrics) - len(failed_cases),
        "failed_case_count": len(failed_cases),
        "failure_rate": len(failed_cases) / len(metrics) if metrics else None,
        "recall_at_k": average("recall_at_k"),
        "mrr": average("reciprocal_rank"),
        "ndcg_at_k": average("ndcg_at_k"),
        "citation_precision": average("citation_precision"),
        "citation_coverage": average("citation_coverage"),
        "status_accuracy": sum(statuses) / len(statuses) if statuses else None,
        "refusal_accuracy": sum(refusal_values) / len(refusal_values) if refusal_values else None,
        "p50_latency_ms": median(latency_values) if latency_values else None,
        "p95_latency_ms": percentile(latency_values, 95),
        "total_cost_microunits": sum(cost_values),
        "average_cost_microunits": sum(cost_values) / len(cost_values) if cost_values else None,
    }
