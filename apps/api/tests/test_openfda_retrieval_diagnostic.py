from pathlib import Path


REPORT = Path(__file__).resolve().parents[3] / "docs" / "evaluation-pilots" / "openfda-controlled-retrieval-diagnostic-v1.md"
ROOT_CAUSE_REPORT = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "evaluation-pilots"
    / "openfda-controlled-retrieval-root-cause-v1.md"
)
STEP7_REPORT = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "evaluation-pilots"
    / "openfda-controlled-retrieval-step7-rrf-v1.md"
)
QUALITY_GATE_REPORT = (
    Path(__file__).resolve().parents[3]
    / "docs"
    / "evaluation-pilots"
    / "openfda-controlled-retrieval-quality-gate-v2.md"
)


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


def test_openfda_root_cause_classification_preserves_uncertainty_and_gate():
    report = ROOT_CAUSE_REPORT.read_text(encoding="utf-8")

    assert "155a430" in report
    assert "264 existing chunks" in report
    assert "**Ruled out for this run**" in report
    assert "**Unconfirmed**" in report
    assert "**Status: unresolved; evidence insufficient to select one dominant root cause.**" in report
    assert "FAIL / HOLD" in report
    assert "Do not lower the threshold" in report
    assert "No threshold, ranking, fallback, authorization, source registry, embedding, or index change made." in report


def test_openfda_step7_report_records_bounded_experiment_and_no_promotion():
    report = STEP7_REPORT.read_text(encoding="utf-8")

    assert "afbebd26-37c3-4950-a181-77e79bf68c5b" in report
    assert "minimum_contributors=1" in report
    assert "same 264 indexed chunks" in report
    assert "Production/default promotion: rejected for now." in report
    assert "FAIL / HOLD" in report
    assert "not a silent Vector-to-Keyword fallback" in report


def test_openfda_step8_quality_gate_report_records_fixed_runs_and_boundary():
    report = QUALITY_GATE_REPORT.read_text(encoding="utf-8")

    assert "0d6d2023-82f8-42e4-9dcb-987467d293bc" in report
    assert "dbbeba80-5f5d-461c-8e95-4dd37ae491b3" in report
    assert "4abd96d2-34bf-4290-8ebf-ba6002bd49e2" in report
    assert "264 indexed and embedded chunks" in report
    assert "FAIL / HOLD" in report
    assert "Keyword remains the default" in report
    assert "ordinary frontend must not expose a Vector/RRF strategy switch" in report
    assert "minimum_contributors=1" in report
    assert "do not contain a new `retrieval_diagnostics` object" in report
    assert "Do not expand beyond the five authorized records" in report
