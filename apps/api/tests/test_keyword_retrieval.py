from datetime import date
import json
from pathlib import Path

import pytest

from app.ingestion.openfda import chunk_openfda_label, parse_cleaned_openfda_record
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


def controlled_arthrotec_chunks() -> list[EvidenceChunk]:
    path = Path(__file__).resolve().parents[3] / "data/openfda-cleaned/drug-label-0001-of-0014.ndjson"
    record = next(
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if json.loads(line)["source_record_number"] == 1
    )
    label = parse_cleaned_openfda_record(record)
    return [
        EvidenceChunk(
            chunk_id=f"arthrotec-{index}",
            text=chunk.text,
            document_id=label.label_id,
            document_title=label.title,
            document_version=f"{label.version}-{label.effective_date:%Y%m%d}",
            effective_date=label.effective_date,
            source_url=label.source_url,
            page_number=0,
            section_path=chunk.section_path,
        )
        for index, chunk in enumerate(chunk_openfda_label(label), start=1)
    ]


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
    ("query", "section_path", "expected_term"),
    (
        ("ARTHROTEC 使用时需要注意什么", ("Warnings and cautions",), "warnings and cautions"),
        ("ARTHROTEC 有什么副作用", ("Adverse reactions",), "adverse reactions"),
        ("ARTHROTEC 禁忌症", ("Contraindications",), "contraindications"),
        ("ARTHROTEC 治什么", ("Indications and usage",), "indications and usage"),
        ("ARTHROTEC 给药方式", ("Dosage and administration",), "dosage and administration"),
        ("ARTHROTEC 怀孕", ("Pregnancy",), "pregnancy"),
        ("ARTHROTEC 小孩", ("Pediatric use",), "pediatric use"),
        ("ARTHROTEC 老人", ("Geriatric use",), "geriatric use"),
    ),
)
def test_openfda_chinese_intents_match_english_label_sections(
    query: str,
    section_path: tuple[str, ...],
    expected_term: str,
):
    chunks = [
        EvidenceChunk(
            "arthrotec-target",
            "English OpenFDA label text.",
            "arthrotec",
            "ARTHROTEC",
            "v1",
            date(2025, 8, 14),
            "https://example.test",
            0,
            section_path,
        ),
        EvidenceChunk(
            "other-section",
            "Unrelated label text.",
            "arthrotec",
            "ARTHROTEC",
            "v1",
            date(2025, 8, 14),
            "https://example.test",
            0,
            ("Description",),
        ),
    ]

    results = KeywordRetriever().search(query, chunks)

    assert [result.chunk.chunk_id for result in results] == ["arthrotec-target"]
    assert expected_term in results[0].matched_terms


def test_openfda_chinese_intent_uses_a_selected_label_without_requiring_its_name_in_the_query():
    chunks = [
        EvidenceChunk(
            "arthrotec-precautions",
            "English OpenFDA label text.",
            "arthrotec",
            "ARTHROTEC",
            "v1",
            date(2025, 8, 14),
            "https://example.test",
            0,
            ("Warnings and cautions",),
        )
    ]

    results = KeywordRetriever().search("使用时需要注意什么", chunks)

    assert [result.chunk.chunk_id for result in results] == ["arthrotec-precautions"]


def test_openfda_named_chinese_intent_scopes_to_the_named_label_without_a_selected_filter():
    chunks = [
        EvidenceChunk(
            "arthrotec-precautions",
            "English OpenFDA label text.",
            "arthrotec",
            "ARTHROTEC",
            "v1",
            date(2025, 8, 14),
            "https://example.test/arthrotec",
            0,
            ("Warnings and cautions",),
        ),
        EvidenceChunk(
            "bupropion-precautions",
            "English OpenFDA label text.",
            "bupropion",
            "BUPROPION",
            "v1",
            date(2025, 8, 14),
            "https://example.test/bupropion",
            0,
            ("Warnings and precautions",),
        ),
    ]

    results = KeywordRetriever().search("ARTHROTEC 使用时需要注意什么", chunks)

    assert [result.chunk.chunk_id for result in results] == ["arthrotec-precautions"]


def test_openfda_chinese_intent_does_not_substitute_a_selected_label_for_an_unknown_medicine():
    chunks = [
        EvidenceChunk(
            "arthrotec-precautions",
            "English OpenFDA label text.",
            "arthrotec",
            "ARTHROTEC",
            "v1",
            date(2025, 8, 14),
            "https://example.test",
            0,
            ("Warnings and cautions",),
        )
    ]

    assert KeywordRetriever().search("阿司匹林注意事项", chunks) == []


def test_openfda_drug_name_is_not_a_fallback_for_an_unsupported_price_question():
    chunks = [
        EvidenceChunk(
            "arthrotec-precautions",
            "ARTHROTEC English OpenFDA label text.",
            "arthrotec",
            "ARTHROTEC",
            "v1",
            date(2025, 8, 14),
            "https://example.test",
            0,
            ("Warnings and cautions",),
        )
    ]

    assert KeywordRetriever().search("ARTHROTEC 2026年零售价格是多少", chunks) == []


@pytest.mark.parametrize(
    ("query", "expected_section"),
    (
        ("ARTHROTEC 使用时需要注意什么", "Warnings and cautions"),
        ("ARTHROTEC 有什么副作用", "Adverse reactions"),
        ("ARTHROTEC 禁忌症", "Contraindications"),
    ),
)
def test_controlled_arthrotec_chinese_intents_match_real_openfda_sections(
    query: str,
    expected_section: str,
):
    all_chunks = controlled_arthrotec_chunks()

    unfiltered_results = KeywordRetriever().search(query, all_chunks)
    selected_record_results = KeywordRetriever().search(
        query.removeprefix("ARTHROTEC "),
        all_chunks,
    )

    assert unfiltered_results
    assert selected_record_results
    assert {result.chunk.section_path[0].casefold() for result in unfiltered_results} == {
        expected_section.casefold()
    }
    assert {result.chunk.section_path[0].casefold() for result in selected_record_results} == {
        expected_section.casefold()
    }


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
        ("ARTHROTEC 有什么副作用", "adverse_reactions"),
        ("ARTHROTEC 禁用", "contraindications"),
        ("ARTHROTEC 治什么", "indications_and_usage"),
        ("ARTHROTEC 给药方式", "dosage_and_administration"),
        ("ARTHROTEC 适应症", "indications_and_usage"),
        ("ARTHROTEC 孕期", "pregnancy"),
        ("ARTHROTEC 小孩", "pediatric_use"),
        ("ARTHROTEC 老人", "geriatric_use"),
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
