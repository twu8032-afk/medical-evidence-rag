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


def write_candidate_pool(tmp_path, source: Path, *, record_number: int = 7) -> Path:
    pool = tmp_path / "candidate-pool.jsonl"
    pool.write_text(
        json.dumps(
            {
                "source_file": source.name,
                "source_record_number": record_number,
                "id": "label-id",
                "set_id": "set-id",
                "version": "3",
                "effective_time": "20260922",
                "source_sha256": "b" * 64,
                "cleaner_version": "openfda-label-cleaner-v1",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return pool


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
    assert "- label_name: Example®" in document
    assert "- label_name_source: openfda.brand_name" in document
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


def test_review_uses_shared_label_name_for_cleaned_fallback_fields(tmp_path):
    record = sample_record()
    record["metadata"] = {
        "id": "label-id",
        "set_id": "set-id",
        "version": "3",
        "effective_time": "20260922",
    }
    record["retrieval_fields"]["product_ndc"] = ["12345-678-90"]
    source = write_ndjson(tmp_path, record)

    document = review.render_review(review.selected_record(source, 7), source)

    assert "# 12345-678-90" in document
    assert "- label_name: 12345-678-90" in document
    assert "- label_name_source: retrieval_fields.product_ndc" in document


def test_review_batch_reads_candidate_pool_renders_provenance_and_never_changes_ndjson(tmp_path):
    source = write_ndjson(tmp_path, sample_record())
    pool = write_candidate_pool(tmp_path, source)
    before = hashlib.sha256(source.read_bytes()).hexdigest()

    entries = review.read_candidate_pool(pool, project_root=tmp_path)
    rendered = review.render_candidate_reviews(entries)
    output_dir = tmp_path / "reviews"
    assert review.write_candidate_reviews(output_dir, rendered) == 1

    output = output_dir / "drug-label-record-000007.md"
    document = output.read_text(encoding="utf-8")
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before
    assert "- source_file: drug-label.ndjson" in document
    assert "- source_record_number: 7" in document
    assert "- id: label-id" in document
    assert "- set_id: set-id" in document
    assert "- version: 3" in document
    assert "- effective_time: 20260922" in document
    assert "- content_sha256: " + "a" * 64 in document
    assert "- source_sha256: " + "b" * 64 in document
    assert "- cleaner_version: openfda-label-cleaner-v1" in document


def test_review_batch_rejects_duplicate_record_and_existing_output(tmp_path):
    source = write_ndjson(tmp_path, sample_record())
    pool = write_candidate_pool(tmp_path, source)
    duplicate = pool.read_text(encoding="utf-8")
    pool.write_text(duplicate + duplicate, encoding="utf-8")

    with pytest.raises(ValueError, match="duplicates source_file and source_record_number"):
        review.read_candidate_pool(pool, project_root=tmp_path)

    pool.write_text(duplicate, encoding="utf-8")
    reviews = review.render_candidate_reviews(review.read_candidate_pool(pool, project_root=tmp_path))
    output_dir = tmp_path / "reviews"
    output_dir.mkdir()
    (output_dir / "drug-label-record-000007.md").write_text("existing", encoding="utf-8")
    with pytest.raises(ValueError, match="will not be overwritten"):
        review.write_candidate_reviews(output_dir, reviews)


def test_review_batch_reports_the_specific_candidate_when_one_record_cannot_be_rendered(tmp_path):
    source = write_ndjson(tmp_path, sample_record())
    pool = write_candidate_pool(tmp_path, source, record_number=8)

    entries = review.read_candidate_pool(pool, project_root=tmp_path)
    with pytest.raises(ValueError, match=r"Unable to render candidate drug-label\.ndjson#8"):
        review.render_candidate_reviews(entries)
