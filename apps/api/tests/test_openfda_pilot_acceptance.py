from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
REPORT = REPOSITORY_ROOT / "docs/openfda-controlled-pilot-v1-acceptance.md"


def test_openfda_acceptance_report_covers_all_frozen_records_and_safety_boundary():
    report = REPORT.read_text(encoding="utf-8")

    expected_records = (
        "ARTHROTEC",
        "bupropion",
        "PACLITAXEL PROTEIN BOUND PARTICLES ALBUMIN BOUND",
        "Bleomycin",
        "Amikacin Sulfate",
    )
    for record in expected_records:
        assert report.count(f"| {record} |") == 2

    assert report.count("| `published` |") == 5
    assert report.count("| `PASS` |") == 5
    assert "OpenFDA chunk embeddings: `0`" in report
    assert "OpenFDA vector indexes: `0`" in report
    assert "embedding" in report
    assert "external model transmission" in report
    assert "clinical validation" in report
    assert "direct bulk ingestion" in report
    assert "The Embedding Authorization Gate is now approved" in report
