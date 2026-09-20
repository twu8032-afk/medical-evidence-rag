from pathlib import Path

from app.core.config import Settings


def test_default_source_registry_paths_resolve_from_repository_root():
    settings = Settings()

    assert settings.source_registry_root == Path(__file__).resolve().parents[3] / "source" / "_registry"
    assert settings.source_registry_manifest_path == Path(__file__).resolve().parents[3] / "docs" / "source-registry.json"
