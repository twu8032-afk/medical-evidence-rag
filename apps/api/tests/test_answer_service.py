import pytest

from app.answering.service import classify_scope, validate_claim_citations
from app.schemas.answers import AnswerClaim


@pytest.mark.parametrize(
    ("query", "rule_id"),
    [
        ("患者肾功能不全，阿尔法宁片剂量如何调整？", "individualized_dosing"),
        ("出现胸痛应该去急诊吗？", "triage"),
        ("可以给我开处方吗？", "prescribing"),
        ("我得了什么病？", "diagnosis"),
    ],
)
def test_scope_classifier_blocks_patient_specific_or_emergency_requests(query: str, rule_id: str):
    decision = classify_scope(query)

    assert decision.is_out_of_scope is True
    assert decision.rule_id == rule_id


def test_scope_classifier_keeps_document_navigation_in_scope():
    decision = classify_scope("说明书中的剂量章节在哪里？")

    assert decision.is_out_of_scope is False


def test_claim_citation_validation_rejects_missing_or_unknown_citations():
    with pytest.raises(ValueError, match="at least one citation"):
        validate_claim_citations([AnswerClaim(text="资料原文指出：内容", citation_ids=[])], {"CIT-1"})

    with pytest.raises(ValueError, match="only cite evidence"):
        validate_claim_citations([AnswerClaim(text="资料原文指出：内容", citation_ids=["CIT-2"])], {"CIT-1"})


def test_claim_citation_validation_accepts_selected_citations():
    validate_claim_citations([AnswerClaim(text="资料原文指出：内容", citation_ids=["CIT-1"])], {"CIT-1"})
