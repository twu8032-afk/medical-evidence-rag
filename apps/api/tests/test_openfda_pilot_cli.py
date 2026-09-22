import json

import pytest

from app.ingestion.openfda_pilot_cli import _selected_record


def test_selected_record_uses_exact_source_record_number(tmp_path):
    source = tmp_path / "labels.ndjson"
    source.write_text(
        "\n".join(
            json.dumps({"source_record_number": value, "retrieval_fields": {}}) for value in (1, 10)
        )
        + "\n",
        encoding="utf-8",
    )

    selected = json.loads(_selected_record(source, 1))

    assert selected["source_record_number"] == 1


def test_selected_record_rejects_missing_or_invalid_record_numbers(tmp_path):
    source = tmp_path / "labels.ndjson"
    source.write_text('{"source_record_number":2}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="positive"):
        _selected_record(source, 0)
    with pytest.raises(ValueError, match="not found"):
        _selected_record(source, 1)
