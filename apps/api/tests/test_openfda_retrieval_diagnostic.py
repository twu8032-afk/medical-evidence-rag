from pathlib import Path


REPORT = Path(__file__).resolve().parents[3] / "docs" / "evaluation-pilots" / "openfda-controlled-retrieval-diagnostic-v1.md"


def test_openfda_retrieval_diagnostic_is_a_bounded_auditable_report():
    report = REPORT.read_text(encoding="utf-8")

    assert "13fbab27-99e2-4db5-a94d-285451764506" in report
    assert "1f05ffcf-e62f-4af3-9c53-a2b635558e50" in report
    assert "4abd96d2-34bf-4290-8ebf-ba6002bd49e2" in report
    assert "264 of 264 chunks have embeddings" in report
    assert report.count("| `fact_retrieval` |") == 3
    assert report.count("| `term_retrieval` |") == 2
    assert "| `no_answer` |" in report
    assert "| `out_of_scope` |" in report
    assert "FAIL / HOLD" in report
    assert "No threshold change is made in this report." in report
    assert "must not expose a Vector/RRF strategy switch" in report


def test_openfda_retrieval_diagnostic_records_expected_citations():
    report = REPORT.read_text(encoding="utf-8")

    expected_citations = (
        "CIT-a795ab12867a-38-20250814-20250814-F-C003",
        "CIT-992ad362ae4d-4-20220113-20220113-F-C007",
        "CIT-ab3d308a61e4-9-20230501-20230501-F-C002",
        "CIT-ab3d308a61e4-9-20230501-20230501-F-C008",
        "CIT-f687cae14ec8-7-20241010-20241010-F-C011",
        "CIT-c994f632aa19-4-20180129-20180129-F-C006",
        "CIT-a795ab12867a-38-20250814-20250814-F-C007",
    )

    for citation_id in expected_citations:
        assert citation_id in report
