import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts" / "preview_ndjson.py"
SPEC = importlib.util.spec_from_file_location("preview_ndjson", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
preview_ndjson = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preview_ndjson)


def test_preview_reader_selects_exact_record_and_preserves_html_source(tmp_path):
    source = tmp_path / "labels.ndjson"
    source.write_text(
        "\n".join(
            (
                json.dumps({"source_record_number": 1, "html_source_fields": {}}),
                json.dumps(
                    {
                        "source_record_number": 10,
                        "html_source_fields": {"dosage_and_administration[0]": "<table><tr><td>10 mg</td></tr></table>"},
                    }
                ),
            )
        )
        + "\n",
        encoding="utf-8",
    )

    selected = preview_ndjson.selected_record(source, 10)

    assert selected["source_record_number"] == 10
    assert "<table>" in selected["html_source_fields"]["dosage_and_administration[0]"]


def test_preview_reader_rejects_missing_invalid_or_malformed_records(tmp_path):
    source = tmp_path / "labels.ndjson"
    source.write_text('{"source_record_number":1}\nnot-json\n', encoding="utf-8")

    with pytest.raises(ValueError, match="positive"):
        preview_ndjson.selected_record(source, 0)
    with pytest.raises(ValueError, match="Invalid JSON on NDJSON line 2"):
        preview_ndjson.selected_record(source, 2)


def test_preview_reader_prints_unicode_html_source_fields_with_utf8(tmp_path, capsys):
    source = tmp_path / "labels.ndjson"
    source.write_text(
        '{"source_record_number":1,"html_source_fields":{"dosage[0]":"<table><tr><td>5 mg \u00ae</td></tr></table>"}}\n',
        encoding="utf-8",
    )

    preview_ndjson.print_record(preview_ndjson.selected_record(source, 1))
    output = capsys.readouterr().out

    assert "=== HTML source fields (1) ===" in output
    assert "5 mg \u00ae" in output
    assert "<table>" in output
