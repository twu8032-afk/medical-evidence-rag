import importlib.util
import json
import sys
from pathlib import Path

import pytest


SCRIPT_PATH = Path(__file__).parents[3] / "scripts" / "find_openfda_candidates.py"
SPEC = importlib.util.spec_from_file_location("find_openfda_candidates", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
finder = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = finder
SPEC.loader.exec_module(finder)


def cleaned_record(record_number: int, *, include_table: bool = False) -> dict[str, object]:
    html = "<table><tr><th>Dose</th></tr><tr><td>5 mg</td></tr></table>" if include_table else "<p>Text</p>"
    return {
        "source_record_number": record_number,
        "retrieval_fields": {
            "boxed_warning": ["Warning"],
            "dosage_and_administration": ["Dose"],
            "contraindications": ["Contraindication"],
            "adverse_reactions": ["Reaction"],
        },
        "metadata": {
            "id": f"id-{record_number}",
            "set_id": f"set-{record_number}",
            "version": "2",
            "effective_time": "20260922",
            "openfda": {"brand_name": [f"Brand {record_number}"]},
        },
        "html_source_fields": {"dosage_and_administration[0]": html},
    }


def write_ndjson(tmp_path, *records: dict[str, object]) -> Path:
    source = tmp_path / "labels.ndjson"
    source.write_text("\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8")
    return source


def test_candidate_finder_streams_compact_metadata_and_filters_required_fields(tmp_path):
    source = write_ndjson(
        tmp_path,
        cleaned_record(1),
        {
            **cleaned_record(2),
            "retrieval_fields": {"boxed_warning": ["Warning"]},
        },
    )

    candidates = list(
        finder.select_candidates(
            source,
            frozenset({"boxed_warning", "dosage_and_administration"}),
            require_html_table=False,
            limit=10,
        )
    )

    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.source_record_number == 1
    assert candidate.title == "Brand 1"
    assert candidate.label_id == "id-1"
    assert candidate.signal_fields == (
        "boxed_warning",
        "dosage_and_administration",
        "contraindications",
        "adverse_reactions",
    )
    assert candidate.html_source_field_count == 1
    assert not candidate.has_html_table


def test_candidate_finder_can_require_a_preserved_html_table_and_stop_at_limit(tmp_path):
    source = write_ndjson(tmp_path, cleaned_record(1), cleaned_record(2, include_table=True), cleaned_record(3, include_table=True))

    candidates = list(finder.select_candidates(source, frozenset(), require_html_table=True, limit=1))

    assert [candidate.source_record_number for candidate in candidates] == [2]
    assert candidates[0].has_html_table


def test_candidate_finder_rejects_unknown_field_and_invalid_ndjson(tmp_path):
    source = write_ndjson(tmp_path, cleaned_record(1))

    with pytest.raises(ValueError, match="Unknown required field"):
        list(finder.select_candidates(source, frozenset({"not_a_label_field"}), False, 1))

    source.write_text("not-json\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid JSON on NDJSON line 1"):
        list(finder.select_candidates(source, frozenset(), False, 1))


def test_candidate_finder_writes_a_reproducible_pool_across_multiple_inputs(tmp_path):
    first = write_ndjson(tmp_path, cleaned_record(1))
    second = tmp_path / "labels-second.ndjson"
    second.write_text(json.dumps(cleaned_record(2, include_table=True)) + "\n", encoding="utf-8")
    output = tmp_path / "candidate-pool.jsonl"

    count = finder.write_candidate_pool(
        output,
        finder.iter_selected_candidates(
            finder.resolve_sources([first, second], []),
            frozenset({"boxed_warning", "dosage_and_administration"}),
            require_html_table=False,
            limit=10,
        ),
    )

    records = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
    assert count == 2
    assert [record["source_record_number"] for record in records] == [1, 2]
    assert [Path(record["source_file"]).name for record in records] == [first.name, second.name]
    assert records[1]["has_html_table"] is True


def test_candidate_finder_requires_at_least_one_explicit_source():
    with pytest.raises(ValueError, match="at least one"):
        finder.resolve_sources([], [])
