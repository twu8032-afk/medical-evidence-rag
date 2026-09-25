"""Deterministic reciprocal-rank fusion for evaluation-only experiments."""

from collections.abc import Iterable
from dataclasses import dataclass

from app.schemas.evidence import EvidenceSearchResult


@dataclass(frozen=True)
class FusedEvidence:
    result: EvidenceSearchResult
    score: float
    contributing_ranks: dict[str, int]


def _ranked_candidates(
    rankings: dict[str, Iterable[EvidenceSearchResult]],
    rrf_k: int,
) -> tuple[dict[str, float], dict[str, EvidenceSearchResult], dict[str, dict[str, int]]]:
    scores: dict[str, float] = {}
    results: dict[str, EvidenceSearchResult] = {}
    contributing_ranks: dict[str, dict[str, int]] = {}
    for strategy, ranking in rankings.items():
        seen: set[str] = set()
        for rank, result in enumerate(ranking, start=1):
            if result.citation_id in seen:
                continue
            seen.add(result.citation_id)
            results.setdefault(result.citation_id, result)
            scores[result.citation_id] = scores.get(result.citation_id, 0.0) + 1 / (rrf_k + rank)
            contributing_ranks.setdefault(result.citation_id, {})[strategy] = rank
    return scores, results, contributing_ranks


def reciprocal_rank_fusion(
    rankings: dict[str, Iterable[EvidenceSearchResult]],
    rrf_k: int = 60,
    minimum_contributors: int = 1,
) -> list[FusedEvidence]:
    """Merge citation-ranked lists while retaining every source rank used."""
    if rrf_k < 1:
        raise ValueError("rrf_k must be positive.")
    if minimum_contributors < 1:
        raise ValueError("minimum_contributors must be positive.")
    scores, results, contributing_ranks = _ranked_candidates(rankings, rrf_k)
    return sorted(
        (
            FusedEvidence(results[citation_id], score, contributing_ranks[citation_id])
            for citation_id, score in scores.items()
            if len(contributing_ranks[citation_id]) >= minimum_contributors
        ),
        key=lambda item: (-item.score, item.result.citation_id),
    )


def reciprocal_rank_fusion_diagnostics(
    rankings: dict[str, Iterable[EvidenceSearchResult]],
    rrf_k: int = 60,
    minimum_contributors: int = 1,
) -> dict[str, object]:
    """Describe consensus filtering without changing the fusion result."""
    if rrf_k < 1:
        raise ValueError("rrf_k must be positive.")
    if minimum_contributors < 1:
        raise ValueError("minimum_contributors must be positive.")
    materialized = {strategy: list(ranking) for strategy, ranking in rankings.items()}
    scores, _, contributing_ranks = _ranked_candidates(materialized, rrf_k)
    contributor_counts = {citation_id: len(ranks) for citation_id, ranks in contributing_ranks.items()}
    filtered = {
        citation_id: {
            "contributor_count": contributor_counts[citation_id],
            "contributing_ranks": contributing_ranks[citation_id],
            "rrf_score": scores[citation_id],
            "reason": f"requires_{minimum_contributors}_contributors",
        }
        for citation_id in sorted(contributor_counts)
        if contributor_counts[citation_id] < minimum_contributors
    }
    return {
        "branch_counts": {strategy: len(list(ranking)) for strategy, ranking in materialized.items()},
        "union_count": len(contributor_counts),
        "fused_count_before_limit": sum(
            count >= minimum_contributors for count in contributor_counts.values()
        ),
        "minimum_contributors": minimum_contributors,
        "filtered_by_consensus": filtered,
    }
