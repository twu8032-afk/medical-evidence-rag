"""Deterministic reciprocal-rank fusion for evaluation-only experiments."""

from collections.abc import Iterable
from dataclasses import dataclass

from app.schemas.evidence import EvidenceSearchResult


@dataclass(frozen=True)
class FusedEvidence:
    result: EvidenceSearchResult
    score: float
    contributing_ranks: dict[str, int]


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
    return sorted(
        (
            FusedEvidence(results[citation_id], score, contributing_ranks[citation_id])
            for citation_id, score in scores.items()
            if len(contributing_ranks[citation_id]) >= minimum_contributors
        ),
        key=lambda item: (-item.score, item.result.citation_id),
    )
