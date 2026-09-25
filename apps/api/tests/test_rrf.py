from datetime import date
from uuid import uuid4

import pytest

from app.db.models import DocumentType
from app.evaluation.rrf import reciprocal_rank_fusion, reciprocal_rank_fusion_diagnostics
from app.schemas.evidence import EvidenceSearchResult


def result(citation_id: str) -> EvidenceSearchResult:
    return EvidenceSearchResult(
        citation_id=citation_id,
        score=1.0,
        matched_terms=[],
        document_title="演示资料",
        organization="演示机构",
        document_type=DocumentType.DRUG_LABEL,
        version="v1",
        effective_date=date(2024, 1, 1),
        section_path=["章节"],
        page_start=1,
        page_end=1,
        excerpt="原文",
        source_url="https://example.invalid",
        index_version_id=uuid4(),
    )


def test_rrf_deduplicates_citations_and_retains_contributing_ranks():
    fused = reciprocal_rank_fusion(
        {
            "keyword": [result("CIT-a"), result("CIT-b")],
            "vector": [result("CIT-b"), result("CIT-a"), result("CIT-b")],
        },
        rrf_k=10,
    )

    assert [item.result.citation_id for item in fused] == ["CIT-a", "CIT-b"]
    assert fused[0].contributing_ranks == {"keyword": 1, "vector": 2}
    assert fused[1].contributing_ranks == {"keyword": 2, "vector": 1}


def test_rrf_requires_positive_constant():
    with pytest.raises(ValueError, match="positive"):
        reciprocal_rank_fusion({"keyword": [result("CIT-a")]}, rrf_k=0)


def test_rrf_can_require_consensus_across_rankings():
    fused = reciprocal_rank_fusion(
        {
            "keyword": [result("CIT-a"), result("CIT-shared")],
            "vector": [result("CIT-shared"), result("CIT-vector-only")],
        },
        minimum_contributors=2,
    )

    assert [item.result.citation_id for item in fused] == ["CIT-shared"]


def test_rrf_diagnostics_explain_consensus_filtering():
    diagnostics = reciprocal_rank_fusion_diagnostics(
        {
            "keyword": [result("CIT-keyword"), result("CIT-shared")],
            "vector": [result("CIT-shared"), result("CIT-vector")],
        },
        minimum_contributors=2,
    )

    assert diagnostics["branch_counts"] == {"keyword": 2, "vector": 2}
    assert diagnostics["union_count"] == 3
    assert diagnostics["fused_count_before_limit"] == 1
    assert diagnostics["filtered_by_consensus"]["CIT-keyword"]["contributing_ranks"] == {"keyword": 1}
    assert diagnostics["filtered_by_consensus"]["CIT-keyword"]["reason"] == "requires_2_contributors"
