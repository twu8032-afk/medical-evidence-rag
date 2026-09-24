import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

import app.ingestion.openfda_pilot_cli as pilot_cli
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


@pytest.mark.asyncio
async def test_run_uses_repository_root_for_independently_mounted_docker_manifest(monkeypatch, tmp_path):
    source = tmp_path / "labels.ndjson"
    source.write_text(json.dumps({"source_record_number": 1}) + "\n", encoding="utf-8")
    mounted_manifest = tmp_path / "source-manifests" / "source-registry.json"
    mounted_manifest.parent.mkdir()
    settings = SimpleNamespace(
        source_registry_manifest_path=mounted_manifest,
        source_registry_root=tmp_path / "source-registry",
        database_url="postgresql+asyncpg://unused",
    )
    observed: dict[str, object] = {}

    def fake_load_pilot(manifest, entries, registry_manifest, project_root):
        observed["pilot_project_root"] = project_root
        return SimpleNamespace(license_notice="test license")

    def fake_authorize(pilot, project_root, input_path, record_number, source_bytes):
        observed["record_project_root"] = project_root
        return SimpleNamespace(source_file="source/labels.ndjson", source_sha256="sha256")

    class FakeDatabase:
        engine = object()

        async def dispose(self):
            observed["disposed"] = True

    async def fake_import(*args):
        observed["import_called"] = True
        return SimpleNamespace(ingestion_id=uuid4(), chunk_count=1)

    monkeypatch.setattr(pilot_cli, "get_settings", lambda: settings)
    monkeypatch.setattr(pilot_cli, "REPOSITORY_ROOT", tmp_path / "app")
    monkeypatch.setattr(pilot_cli, "load_source_registry", lambda *args, **kwargs: ())
    monkeypatch.setattr(pilot_cli, "load_openfda_authorized_pilot", fake_load_pilot)
    monkeypatch.setattr(pilot_cli, "authorize_openfda_record", fake_authorize)
    monkeypatch.setattr(pilot_cli, "SqlAlchemyDatabase", lambda *_: FakeDatabase())
    monkeypatch.setattr(pilot_cli, "import_openfda_label", fake_import)

    exit_code = await pilot_cli._run(
        SimpleNamespace(
            input=source,
            record_number=1,
            authorized_pilot_manifest=tmp_path / "pilot.json",
            token_limit=700,
            overlap_tokens=100,
        )
    )

    assert exit_code == 0
    assert observed["pilot_project_root"] == tmp_path / "app"
    assert observed["record_project_root"] == tmp_path / "app"
    assert observed["import_called"] is True
    assert observed["disposed"] is True
