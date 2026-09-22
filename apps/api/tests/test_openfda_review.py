import hashlib
import importlib.util
import json
from pathlib import Path

import pytest


SCRIPT_PATH = Path(__file__).parents[3] / "scripts" / "review_openfda.py"
SPEC = importlib.util.spec_from_file_location("review_openfda", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)


def sample_record() -> dict[str, object]:
    return {
        "source_record_number": 7,
        "content_sha256": "a" * 64,
        "retrieval_fields": {
            "boxed_warning": ["<paragraph>Serious &#x2022; warning <linkHtml href='#source'>details</linkHtml>.</paragraph>"],
            "dosage_and_administration": ["<paragraph>Take once daily.<br/>With food.</paragraph><list><item>Do not split.</item><item>Use water.</item></list>"],
            "contraindications": ["<p>Do not use in pregnancy.</p>"],
            "adverse_reactions": ["<p>Nausea.</p>"],
            "drug_interactions": ["<p>See interaction table.</p>"],
        },
        "metadata": {
            "id": "label-id",
            "set_id": "set-id",
            "version": "3",
            "effective_time": "20260922",
            "openfda": {"brand_name": ["Example®"]},
        },
        "html_source_fields": {
            "drug_interactions[0]": "<table><tr><th>Drug</th><th>Effect</th></tr><tr><td>A</td><td>Increase</td></tr></table>"
        },
    }


def write_ndjson(tmp_path, record: dict[str, object]) -> Path:
    source = tmp_path / "drug-label.ndjson"
    source.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    return source


def test_review_exactly_reads_and_renders_provenance_sections_lists_entities_links_and_tables(tmp_path):
    source = write_ndjson(tmp_path, sample_record())
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    document = review.render_review(review.selected_record(source, 7), source)

    assert source.read_bytes()
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert "# Example®" in document
    assert "- source_file: drug-label.ndjson" in document
    assert "- source_record_number: 7" in document
    assert "- id: label-id" in document
    assert "- set_id: set-id" in document
    assert "- version: 3" in document
    assert "- effective_time: 20260922" in document
    assert "- content_sha256: " + "a" * 64 in document
    assert "## Boxed Warning" in document
    assert "Serious • warning details." in document
    assert "Take once daily.\nWith food." in document
    assert "- Do not split." in document
    assert "## Tables" in document
    assert "| Drug | Effect |" in document
    assert "| A | Increase |" in document
    assert "<paragraph>" not in document


def test_review_preserves_unsafe_table_as_explicit_raw_html_fallback(tmp_path):
    record = sample_record()
    record["html_source_fields"] = {
        "drug_interactions[0]": "<table><tr><th colspan='2'>Header</th></tr><tr><td>A</td><td>B</td></tr></table>"
    }
    source = write_ndjson(tmp_path, record)

    document = review.render_review(review.selected_record(source, 7), source)

    assert "HTML table detected but could not be safely rendered; raw HTML preserved below." in document
    assert "```html" in document
    assert "colspan='2'" in document


def test_review_handles_malformed_markup_and_missing_record_without_crashing(tmp_path):
    source = write_ndjson(tmp_path, sample_record())
    assert review.readable_markup("<paragraph>Broken <item>text") == "Broken\n- text"
    assert review.markdown_tables("<table><tr><th>Unclosed") == [None]

    with pytest.raises(ValueError, match="not found"):
        review.selected_record(source, 8)
