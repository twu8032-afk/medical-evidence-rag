from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.registry.catalog import REGISTRY_ROOT


def test_default_source_registry_paths_resolve_from_repository_root():
    settings = Settings()

    assert settings.source_registry_root == Path(__file__).resolve().parents[3] / "source" / "_registry"
    assert settings.source_registry_manifest_path == Path(__file__).resolve().parents[3] / "docs" / "source-registry.json"


def test_default_catalog_registry_root_resolves_from_repository_root():
    assert REGISTRY_ROOT == Path(__file__).resolve().parents[3] / "source" / "_registry"


def test_generation_defaults_to_disabled_without_generation_environment(monkeypatch):
    for name in (
        "GENERATION_ENABLED",
        "GENERATION_PROVIDER",
        "GENERATION_MODEL",
        "GENERATION_API_BASE_URL",
        "GENERATION_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.generation_enabled is False
    assert settings.generation_api_key == ""
    assert settings.generation_available is False


def test_generation_is_unavailable_without_a_dedicated_api_key():
    settings = Settings(_env_file=None, generation_enabled=True)

    assert settings.generation_available is False


def test_generation_is_unavailable_when_explicitly_disabled():
    settings = Settings(_env_file=None, generation_enabled=False, generation_api_key="generation-test-key")

    assert settings.generation_available is False


def test_generation_is_available_only_with_the_approved_enabled_configuration(tmp_path):
    settings = Settings(
        _env_file=None,
        generation_enabled=True,
        generation_api_key="generation-test-key",
        generation_tokenizer_artifact_dir=tmp_path,
    )

    assert settings.generation_available is True


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("generation_provider", "other-provider"),
        ("generation_model", "other-model"),
        ("generation_api_base_url", "https://other.example/v1"),
        ("generation_timeout_seconds", 0),
        ("generation_max_retries", -1),
        ("generation_max_chunks", 0),
        ("generation_max_input_tokens", 0),
        ("generation_max_output_tokens", 0),
        ("generation_monthly_budget_usd", "0"),
        ("generation_max_request_cost_usd", "0"),
        ("generation_max_concurrency", 0),
    ],
)
def test_generation_rejects_unapproved_or_invalid_configuration(field, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


def test_generation_rejects_request_cost_larger_than_monthly_budget():
    with pytest.raises(ValidationError, match="generation_max_request_cost_usd"):
        Settings(_env_file=None, generation_monthly_budget_usd="1", generation_max_request_cost_usd="2")


def test_generation_and_embedding_keys_are_independent(tmp_path):
    settings = Settings(
        _env_file=None,
        embedding_api_key="embedding-test-key",
        generation_api_key="generation-test-key",
        generation_enabled=True,
        generation_tokenizer_artifact_dir=tmp_path,
    )

    assert settings.embedding_api_key == "embedding-test-key"
    assert settings.generation_api_key == "generation-test-key"
    assert settings.generation_available is True

    with pytest.raises(ValidationError, match="must be distinct"):
        Settings(_env_file=None, embedding_api_key="shared-test-key", generation_api_key="shared-test-key")
