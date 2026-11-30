from datetime import date

import pytest

from app.ingestion.markdown import EvidenceChunk
from app.retrieval.intents import detect_section_intents
from app.retrieval.keyword import KeywordRetriever


def make_chunk(
    chunk_id: str,
    section_path: tuple[str, ...],
    text: str,
) -> EvidenceChunk:
    return EvidenceChunk(
        chunk_id=chunk_id,
        text=text,
        document_id="warfarin-2026",
        document_title="华法林片说明书",
        document_version="2026 年修订版",
        effective_date=date(2026, 4, 1),
        source_url="https://example.test/warfarin-2026.pdf",
        page_number=4,
        section_path=section_path,
    )


def test_keyword_retrieval_prioritizes_direct_breastfeeding_evidence():
    chunks = [
        make_chunk("a", ("不良反应",), "常见不良反应包括出血、皮疹和恶心。"),
        make_chunk("b", ("孕妇及哺乳期妇女用药",), "哺乳期妇女用药期间应停止哺乳。"),
        make_chunk("c", ("药物相互作用",), "与非甾体抗炎药合用可能增加出血风险。"),
        make_chunk("d", ("注意事项",), "用药期间应定期监测凝血功能。"),
    ]

    results = KeywordRetriever().search("华法林哺乳期要注意什么？", chunks)

    assert [result.chunk.chunk_id for result in results] == ["b", "d"]
    assert "哺乳期" in results[0].matched_terms
    assert results[0].score > results[1].score
    assert "注意" in results[1].matched_terms


def test_keyword_retrieval_returns_no_results_when_no_term_matches():
    chunks = [
        make_chunk("a", ("不良反应",), "常见不良反应包括出血、皮疹和恶心。"),
    ]

    results = KeywordRetriever().search("哺乳期要注意什么？", chunks)

    assert results == []


def test_keyword_retrieval_matches_english_clinical_terms_case_insensitively():
    chunks = [
        make_chunk("a", ("Conditions",), "Erysipelas"),
        make_chunk("b", ("Interventions",), "Amoxicillin"),
    ]

    results = KeywordRetriever().search("erysipelas", chunks)

    assert [result.chunk.chunk_id for result in results] == ["a"]
    assert results[0].matched_terms == ("erysipelas",)


def test_keyword_retrieval_expands_chinese_registry_field_names_to_section_aliases():
    chunks = [
        make_chunk("record", ("Study record",), "NCT ID: NCT02853292\nTitle: Trial"),
        make_chunk("outcome", ("Primary outcomes",), "Occurrence of amoxicillin crystalluria"),
        make_chunk("eligibility", ("Eligibility",), "Inclusion Criteria: adults"),
    ]

    results = KeywordRetriever().search("核对 NCT02853292 登记记录中的主要结局字段。", chunks)

    assert [result.chunk.chunk_id for result in results] == ["outcome"]
    assert results[0].matched_terms == ("primary outcomes",)


def test_keyword_retrieval_excludes_registry_summary_when_a_specific_field_is_requested():
    chunks = [
        make_chunk("record", ("Study record",), "NCT ID: NCT02853292\nTitle: Trial"),
        make_chunk("outcome", ("Primary outcomes",), "Occurrence of amoxicillin crystalluria"),
        make_chunk("eligibility", ("Eligibility",), "Inclusion Criteria: adults"),
    ]

    results = KeywordRetriever().search("核对 NCT02853292 登记记录中的主要结局字段。", chunks)

    assert [result.chunk.chunk_id for result in results] == ["outcome"]


def test_keyword_retrieval_keeps_each_requested_structured_field_for_multi_field_queries():
    chunks = [
        make_chunk("record", ("Study record",), "NCT ID: NCT04082598\nTitle: Trial"),
        make_chunk("design", ("Study design",), "Allocation: RANDOMIZED"),
        make_chunk("outcome", ("Primary outcomes",), "Postoperative infection rate"),
    ]

    results = KeywordRetriever().search("核对 NCT04082598 的研究设计和主要结局字段。", chunks)

    assert [result.chunk.chunk_id for result in results] == ["design", "outcome"]


def test_keyword_retrieval_falls_back_when_the_requested_structured_section_is_absent():
    chunks = [
        make_chunk("record", ("Study record",), "NCT ID: NCT02853292\nTitle: Trial"),
    ]

    results = KeywordRetriever().search("核对 NCT02853292 登记记录中的主要结局字段。", chunks)

    assert [result.chunk.chunk_id for result in results] == ["record"]


def test_openfda_named_drug_and_section_query_excludes_other_drugs_and_sections():
    chunks = [
        EvidenceChunk("arthrotec-warning", "ARTHROTEC warning content", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Boxed warning",)),
        EvidenceChunk("bupropion-warning", "bupropion warning content", "bupropion", "bupropion", "v1", date(2022, 1, 13), "https://example.test", 0, ("Boxed warning",)),
        EvidenceChunk("arthrotec-dose", "ARTHROTEC dose content", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Dosage and administration",)),
    ]

    results = KeywordRetriever().search("ARTHROTEC boxed warning", chunks)

    assert [result.chunk.chunk_id for result in results] == ["arthrotec-warning"]


def test_openfda_chinese_section_alias_matches_same_drug_section():
    chunks = [
        EvidenceChunk("arthrotec-dose", "ARTHROTEC dose content", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Dosage and administration",)),
        EvidenceChunk("arthrotec-warning", "ARTHROTEC warning content", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Boxed warning",)),
    ]

    results = KeywordRetriever().search("ARTHROTEC 用法用量", chunks)

    assert [result.chunk.chunk_id for result in results] == ["arthrotec-dose"]


@pytest.mark.parametrize(
    "query",
    (
        "PACLITAXEL 用法",
        "PACLITAXEL 用量",
        "PACLITAXEL 剂量",
        "PACLITAXEL dosage",
        "PACLITAXEL administration",
        "PACLITAXEL dosage and administration",
    ),
)
def test_openfda_dosage_synonyms_exclude_boxed_warning(query: str):
    chunks = [
        EvidenceChunk("paclitaxel-dose", "PACLITAXEL dosage content", "paclitaxel", "PACLITAXEL", "v1", date(2025, 8, 14), "https://example.test", 0, ("Dosage and administration",)),
        EvidenceChunk("paclitaxel-warning", "PACLITAXEL warning content", "paclitaxel", "PACLITAXEL", "v1", date(2025, 8, 14), "https://example.test", 0, ("Boxed warning",)),
    ]

    results = KeywordRetriever().search(query, chunks)

    assert [result.chunk.chunk_id for result in results] == ["paclitaxel-dose"]


def test_openfda_named_drug_and_section_are_hard_filters_before_ranking():
    chunks = [
        EvidenceChunk("paclitaxel-dose", "PACLITAXEL dosage content", "paclitaxel", "PACLITAXEL", "v1", date(2025, 8, 14), "https://example.test", 0, ("Dosage and administration",)),
        EvidenceChunk("paclitaxel-warning", "PACLITAXEL dosage dosage dosage", "paclitaxel", "PACLITAXEL", "v1", date(2025, 8, 14), "https://example.test", 0, ("Boxed warning",)),
        EvidenceChunk("bupropion-dose", "PACLITAXEL dosage content", "bupropion", "bupropion", "v1", date(2025, 8, 14), "https://example.test", 0, ("Dosage and administration",)),
    ]

    results = KeywordRetriever().search("PACLITAXEL dosage", chunks)

    assert [result.chunk.chunk_id for result in results] == ["paclitaxel-dose"]


def test_openfda_known_section_does_not_fall_back_to_an_unrelated_section():
    chunks = [
        EvidenceChunk("paclitaxel-warning", "PACLITAXEL dosage content", "paclitaxel", "PACLITAXEL", "v1", date(2025, 8, 14), "https://example.test", 0, ("Boxed warning",)),
    ]

    results = KeywordRetriever().search("PACLITAXEL dosage", chunks)

    assert results == []


def test_section_intent_normalization_detects_multiple_requested_label_sections():
    intents = detect_section_intents("PACLITAXEL 禁忌症和不良反应")

    assert [intent.name for intent in intents] == ["contraindications", "adverse_reactions"]


@pytest.mark.parametrize(
    ("query", "intent_name"),
    (
        ("ARTHROTEC 需要注意什么", "warnings_and_precautions"),
        ("ARTHROTEC 适应症", "indications_and_usage"),
        ("ARTHROTEC 孕期", "pregnancy"),
        ("ARTHROTEC 哺乳期", "nursing"),
        ("ARTHROTEC 儿童用药", "pediatric_use"),
        ("ARTHROTEC 老年人用药", "geriatric_use"),
        ("ARTHROTEC 药理作用", "clinical_pharmacology"),
        ("ARTHROTEC 过量用药", "overdosage"),
        ("ARTHROTEC 储存", "storage_and_handling"),
        ("ARTHROTEC 包装规格", "how_supplied"),
        ("ARTHROTEC 患者用药指导", "patient_counseling_information"),
    ),
)
def test_extended_openfda_label_intents_are_detected(query: str, intent_name: str):
    intents = detect_section_intents(query)

    assert [intent.name for intent in intents] == [intent_name]


@pytest.mark.parametrize(
    ("query", "expected_chunk_id"),
    (
        ("ARTHROTEC 需要注意什么", "arthrotec-precautions"),
        ("ARTHROTEC 适应症", "arthrotec-indications"),
        ("ARTHROTEC 哺乳期", "arthrotec-nursing"),
        ("ARTHROTEC 药理作用", "arthrotec-pharmacology"),
        ("ARTHROTEC 储存", "arthrotec-storage"),
    ),
)
def test_extended_openfda_intents_hard_filter_to_their_sections(query: str, expected_chunk_id: str):
    chunks = [
        EvidenceChunk("arthrotec-precautions", "ARTHROTEC precautions", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Warnings and precautions",)),
        EvidenceChunk("arthrotec-indications", "ARTHROTEC indications", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Indications and usage",)),
        EvidenceChunk("arthrotec-nursing", "ARTHROTEC nursing", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Nursing mothers",)),
        EvidenceChunk("arthrotec-pharmacology", "ARTHROTEC pharmacology", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Clinical pharmacology",)),
        EvidenceChunk("arthrotec-storage", "ARTHROTEC storage", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Storage and handling",)),
        EvidenceChunk("arthrotec-warning", "ARTHROTEC precautions precautions precautions", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Boxed warning",)),
    ]

    results = KeywordRetriever().search(query, chunks)

    assert [result.chunk.chunk_id for result in results] == [expected_chunk_id]


def test_openfda_warning_and_boxed_warning_resolve_to_the_same_section():
    chunks = [
        EvidenceChunk("boxed", "ARTHROTEC warning content", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Boxed warning",)),
        EvidenceChunk("cautions", "ARTHROTEC caution content", "arthrotec", "ARTHROTEC", "v1", date(2025, 8, 14), "https://example.test", 0, ("Warnings and cautions",)),
    ]

    plain_warning = KeywordRetriever().search("ARTHROTEC warning", chunks)
    boxed_warning = KeywordRetriever().search("ARTHROTEC boxed warning", chunks)

    assert [result.chunk.chunk_id for result in plain_warning] == ["boxed"]
    assert [result.chunk.chunk_id for result in boxed_warning] == ["boxed"]
