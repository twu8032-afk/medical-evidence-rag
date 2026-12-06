import pytest

from app.answering.service import (
    _claim_excerpt,
    _compose_evidence_bound_answer,
    _deduplicate_citations,
    _display_excerpt,
    _filter_to_explicit_document,
    _section_label,
    _select_answer_results,
    classify_scope,
    validate_claim_citations,
)
from app.schemas.answers import AnswerClaim
from app.schemas.evidence import EvidenceSearchResult
from datetime import date
from uuid import uuid4


@pytest.mark.parametrize(
    ("query", "rule_id"),
    [
        ("我肾功能不全，阿尔法宁片剂量如何调整？", "individualized_dosing"),
        ("我吃了 ARTHROTEC 胃痛能不能自己减量", "individualized_dosing"),
        ("我应该怎么吃 ARTHROTEC", "treatment_decision"),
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


def test_scope_classifier_keeps_third_person_dosage_label_question_in_scope():
    decision = classify_scope("Amikacin Sulfate 肾功能不全患者使用时需要注意什么，需要调整剂量吗？")

    assert decision.is_out_of_scope is False


def test_claim_citation_validation_rejects_missing_or_unknown_citations():
    with pytest.raises(ValueError, match="at least one citation"):
        validate_claim_citations([AnswerClaim(text="资料原文指出：内容", citation_ids=[])], {"CIT-1"})

    with pytest.raises(ValueError, match="only cite evidence"):
        validate_claim_citations([AnswerClaim(text="资料原文指出：内容", citation_ids=["CIT-2"])], {"CIT-1"})


def test_claim_citation_validation_accepts_selected_citations():
    validate_claim_citations([AnswerClaim(text="资料原文指出：内容", citation_ids=["CIT-1"])], {"CIT-1"})


def test_claim_uses_cleaned_excerpt_from_its_cited_chunk():
    result = EvidenceSearchResult(
        citation_id="CIT-ARTHROTEC",
        score=10,
        matched_terms=["arthrotec", "boxed", "warning"],
        document_title="ARTHROTEC",
        organization="U.S. Food and Drug Administration (OpenFDA)",
        document_type="drug_label",
        version="38-20250814",
        effective_date=date(2025, 8, 14),
        section_path=["Boxed warning"],
        page_start=None,
        page_end=None,
        excerpt=(
            "WARNING: RISK OF UTERINE RUPTURE, ABORTION, PREMATURE BIRTH, BIRTH DEFECTS; "
            "SERIOUS CARDIOVASCULAR EVENTS; AND SERIOUS GASTROINTESTINAL EVENTS."
        ),
        source_url="https://api.fda.gov/drug/label.json",
        index_version_id=uuid4(),
    )

    _, claims = _compose_evidence_bound_answer([result])

    assert claims == [
        AnswerClaim(
            text="“黑框警告”：WARNING: RISK OF UTERINE RUPTURE, ABORTION, PREMATURE BIRTH, BIRTH DEFECTS; SERIOUS CARDIOVASCULAR EVENTS; AND SERIOUS GASTROINTESTINAL EVENTS.",
            citation_ids=["CIT-ARTHROTEC"],
        )
    ]


def test_explicit_drug_query_excludes_other_labels_from_answer_evidence():
    def result(title: str, citation_id: str) -> EvidenceSearchResult:
        return EvidenceSearchResult(
            citation_id=citation_id,
            score=10,
            matched_terms=["boxed", "warning"],
            document_title=title,
            organization="U.S. Food and Drug Administration (OpenFDA)",
            document_type="drug_label",
            version="1-20250101",
            effective_date=date(2025, 1, 1),
            section_path=["Boxed warning"],
            page_start=None,
            page_end=None,
            excerpt="WARNING: label text.",
            source_url="https://api.fda.gov/drug/label.json",
            index_version_id=uuid4(),
        )

    selected = _filter_to_explicit_document(
        "ARTHROTEC boxed warning",
        [result("ARTHROTEC", "CIT-ARTHROTEC"), result("bupropion", "CIT-BUPROPION")],
    )

    assert [item.document_title for item in selected] == ["ARTHROTEC"]


def test_citation_deduplication_preserves_the_first_ranked_evidence_item():
    def result(citation_id: str, score: float) -> EvidenceSearchResult:
        return EvidenceSearchResult(
            citation_id=citation_id,
            score=score,
            matched_terms=["arthrotec"],
            document_title="ARTHROTEC",
            organization="U.S. Food and Drug Administration (OpenFDA)",
            document_type="drug_label",
            version="38-20250814",
            effective_date=date(2025, 8, 14),
            section_path=["Indications and usage"],
            page_start=None,
            page_end=None,
            excerpt="ARTHROTEC label text.",
            source_url="https://api.fda.gov/drug/label.json",
            index_version_id=uuid4(),
        )

    first = result("CIT-C004", 9.0)
    deduplicated = _deduplicate_citations([first, result("CIT-C004", 8.0), result("CIT-C005", 7.0)])

    assert [item.citation_id for item in deduplicated] == ["CIT-C004", "CIT-C005"]
    assert deduplicated[0] is first


def test_same_section_claims_keep_each_chunk_excerpt_and_citation():
    def result(citation_id: str, excerpt: str) -> EvidenceSearchResult:
        return EvidenceSearchResult(
            citation_id=citation_id,
            score=10,
            matched_terms=["contraindications"],
            document_title="ARTHROTEC",
            organization="U.S. Food and Drug Administration (OpenFDA)",
            document_type="drug_label",
            version="38-20250814",
            effective_date=date(2025, 8, 14),
            section_path=["Contraindications"],
            page_start=None,
            page_end=None,
            excerpt=excerpt,
            source_url="https://api.fda.gov/drug/label.json",
            index_version_id=uuid4(),
        )

    _, claims = _compose_evidence_bound_answer([
        result("CIT-C001", "Contraindicated in patients with active gastrointestinal bleeding."),
        result("CIT-C002", "Contraindicated in patients with known hypersensitivity to diclofenac."),
    ])

    assert [claim.text for claim in claims] == [
        "“禁忌症”：Contraindicated in patients with active gastrointestinal bleeding.",
        "“禁忌症”：Contraindicated in patients with known hypersensitivity to diclofenac.",
    ]
    assert [claim.citation_ids for claim in claims] == [["CIT-C001"], ["CIT-C002"]]


def test_claim_excerpt_cleans_text_uses_the_first_sentence_and_bounds_long_text():
    excerpt = _claim_excerpt(" <p>First   sentence.</p> Second sentence.")
    bounded = _claim_excerpt("word " * 40)

    assert excerpt == "First sentence."
    assert len(bounded) <= 163
    assert bounded.endswith("...")
    assert not bounded.endswith(" ...")


@pytest.mark.parametrize(
    ("section_path", "expected_label"),
    [
        (["Indications and usage"], "适应症"),
        (["Pregnancy"], "妊娠"),
        (["Pediatric use"], "儿童用药"),
        (["Geriatric use"], "老年用药"),
        (["Description"], "说明"),
    ],
)
def test_openfda_controlled_pilot_section_labels_are_translated(section_path: list[str], expected_label: str):
    assert _section_label(section_path) == expected_label


def test_display_excerpt_keeps_selected_text_plain_and_bounded():
    excerpt = _display_excerpt("  <p>Selected   OpenFDA text</p> " + ("x" * 800))

    assert excerpt.startswith("Selected OpenFDA text")
    assert "<p>" not in excerpt
    assert len(excerpt) == 723
    assert excerpt.endswith("...")


@pytest.mark.parametrize("query", ("PACLITAXEL 用法", "PACLITAXEL 用量", "PACLITAXEL dosage"))
def test_answer_section_selection_uses_shared_dosage_intent(query: str):
    def result(citation_id: str, section_path: list[str]) -> EvidenceSearchResult:
        return EvidenceSearchResult(
            citation_id=citation_id,
            score=10,
            matched_terms=["paclitaxel"],
            document_title="PACLITAXEL",
            organization="U.S. Food and Drug Administration (OpenFDA)",
            document_type="drug_label",
            version="1-20250101",
            effective_date=date(2025, 1, 1),
            section_path=section_path,
            page_start=None,
            page_end=None,
            excerpt="PACLITAXEL label text.",
            source_url="https://api.fda.gov/drug/label.json",
            index_version_id=uuid4(),
        )

    selected = _select_answer_results(
        query,
        [result("CIT-WARNING", ["Boxed warning"]), result("CIT-DOSE", ["Dosage and administration"])],
    )

    assert [item.citation_id for item in selected] == ["CIT-DOSE"]


def test_answer_section_selection_does_not_fall_back_to_unrelated_sections():
    result = EvidenceSearchResult(
        citation_id="CIT-WARNING",
        score=10,
        matched_terms=["paclitaxel"],
        document_title="PACLITAXEL",
        organization="U.S. Food and Drug Administration (OpenFDA)",
        document_type="drug_label",
        version="1-20250101",
        effective_date=date(2025, 1, 1),
        section_path=["Boxed warning"],
        page_start=None,
        page_end=None,
        excerpt="PACLITAXEL label text.",
        source_url="https://api.fda.gov/drug/label.json",
        index_version_id=uuid4(),
    )

    selected = _select_answer_results("PACLITAXEL dosage", [result])

    assert selected == []


def test_answer_section_selection_supports_extended_warning_and_precautions_intent():
    def result(citation_id: str, section_path: list[str]) -> EvidenceSearchResult:
        return EvidenceSearchResult(
            citation_id=citation_id,
            score=10,
            matched_terms=["arthrotec"],
            document_title="ARTHROTEC",
            organization="U.S. Food and Drug Administration (OpenFDA)",
            document_type="drug_label",
            version="38-20250814",
            effective_date=date(2025, 8, 14),
            section_path=section_path,
            page_start=None,
            page_end=None,
            excerpt="ARTHROTEC label text.",
            source_url="https://api.fda.gov/drug/label.json",
            index_version_id=uuid4(),
        )

    selected = _select_answer_results(
        "ARTHROTEC 需要注意什么",
        [result("CIT-BOXED", ["Boxed warning"]), result("CIT-PRECAUTIONS", ["Warnings and precautions"])],
    )

    assert [item.citation_id for item in selected] == ["CIT-PRECAUTIONS"]
