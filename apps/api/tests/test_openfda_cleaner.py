import json
from zipfile import ZipFile

import pytest

from app.ingestion.openfda_cleaner import (
    OpenFdaCleaningError,
    CleaningStatistics,
    clean_openfda_file,
    clean_record,
)


def sample_record() -> dict[str, object]:
    return {
        "boxed_warning": ["<p>Serious <strong>warning</strong>.</p>"],
        "warnings": ["Keep this clinical warning."],
        "contraindications": ["Do not use when contraindicated."],
        "adverse_reactions": ["Nausea"],
        "drug_interactions": ["Interaction text"],
        "pregnancy": ["Pregnancy text"],
        "nursing": ["Nursing text"],
        "pediatric_use": ["Pediatric text"],
        "geriatric_use": ["Geriatric text"],
        "dosage_and_administration": ["Dosage source text"],
        "clinical_pharmacology": ["Pharmacology text"],
        "clinical_studies": ["Study text"],
        "overdosage": ["Overdose text"],
        "description": ["Description text"],
        "indications_and_usage": ["Indication text"],
        "how_supplied": ["Supply text"],
        "storage_and_handling": ["Storage text"],
        "patient_counseling_information": ["Counseling text"],
        "spl_unclassified_section": ["Unclassified text"],
        "warnings_table": [["Column", "Value"]],
        "package_label_principal_display_panel": ["Package panel text"],
        "openfda": {"brand_name": ["ExampleBrand"]},
        "id": "label-id",
        "set_id": "set-id",
        "version": "4",
        "effective_time": "20260922",
        "spl_product_data_elements": ["Product data"],
        "spl_indexing_data_elements": ["Index data"],
        "empty": "   ",
        "empty_list": [],
        "empty_object": {"nested": None},
        "bad": "unreadable \ufffd text",
    }


def test_clean_record_keeps_drug_label_semantics_and_separates_metadata():
    statistics = CleaningStatistics()

    cleaned = clean_record(sample_record(), 7, statistics)

    assert cleaned is not None
    retrieval_fields = cleaned["retrieval_fields"]
    metadata = cleaned["metadata"]
    assert retrieval_fields["boxed_warning"] == ["Serious warning."]
    assert retrieval_fields["warnings_table"] == [["Column", "Value"]]
    assert retrieval_fields["spl_unclassified_section"] == ["Unclassified text"]
    assert "package_label_principal_display_panel" not in retrieval_fields
    assert metadata["openfda"] == {"brand_name": ["ExampleBrand"]}
    assert metadata["id"] == "label-id"
    assert metadata["package_label_principal_display_panel"] == ["Package panel text"]
    assert "empty" not in retrieval_fields
    assert "empty_list" not in retrieval_fields
    assert "empty_object" not in retrieval_fields
    assert "bad" not in retrieval_fields
    assert cleaned["content_sha256"]
    assert cleaned["html_source_fields"] == {"boxed_warning[0]": "<p>Serious <strong>warning</strong>.</p>"}
    assert statistics.html_normalized_strings == 1
    assert statistics.removed_invalid_strings == 1


def test_cleaner_streams_one_json_file_to_ndjson_and_preserves_duplicate_records(tmp_path):
    source = tmp_path / "drug-label.json"
    output = tmp_path / "cleaned" / "drug-label.ndjson"
    report = tmp_path / "reports" / "drug-label.json"
    source.write_text(json.dumps({"results": [sample_record(), sample_record()]}), encoding="utf-8")

    statistics = clean_openfda_file(source, output, report)

    lines = output.read_text(encoding="utf-8").splitlines()
    report_payload = json.loads(report.read_text(encoding="utf-8"))
    assert statistics.input_records == 2
    assert statistics.output_records == 2
    assert len(lines) == 2
    assert json.loads(lines[0])["content_sha256"] == json.loads(lines[1])["content_sha256"]
    assert report_payload["deduplication"].startswith("No physical deletion")


def test_cleaner_accepts_a_single_json_member_zip(tmp_path):
    source = tmp_path / "drug-label.json.zip"
    output = tmp_path / "drug-label.ndjson"
    report = tmp_path / "drug-label.report.json"
    with ZipFile(source, "w") as archive:
        archive.writestr("drug-label.json", json.dumps({"results": [sample_record()]}))

    statistics = clean_openfda_file(source, output, report)

    assert statistics.output_records == 1
    assert output.exists()


def test_cleaner_rejects_zip_archives_with_ambiguous_json_members(tmp_path):
    source = tmp_path / "multiple.json.zip"
    with ZipFile(source, "w") as archive:
        archive.writestr("first.json", "{}")
        archive.writestr("second.json", "{}")

    with pytest.raises(OpenFdaCleaningError, match="exactly one JSON"):
        clean_openfda_file(source, tmp_path / "cleaned.ndjson", tmp_path / "report.json")


def test_cleaner_does_not_overwrite_existing_output_or_report(tmp_path):
    source = tmp_path / "drug-label.json"
    output = tmp_path / "cleaned.ndjson"
    report = tmp_path / "report.json"
    source.write_text(json.dumps({"results": [sample_record()]}), encoding="utf-8")
    output.write_text("existing output\n", encoding="utf-8")

    with pytest.raises(OpenFdaCleaningError, match="already exists"):
        clean_openfda_file(source, output, report)

    assert output.read_text(encoding="utf-8") == "existing output\n"
    assert not report.exists()
