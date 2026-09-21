from datetime import date

from app.ingestion.markdown import EvidenceChunk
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
    assert results[0].matched_terms == ("哺乳期",)
    assert results[0].score > results[1].score
    assert results[1].matched_terms == ("注意",)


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
