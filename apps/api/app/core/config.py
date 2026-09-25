from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


API_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_ROOT = API_ROOT.parents[1] if API_ROOT.parent.name == "apps" else API_ROOT


class Settings(BaseSettings):
    app_name: str = "medical-evidence-api"
    app_environment: str = "development"
    database_url: str = "postgresql+asyncpg://medical_rag:change-me-for-local-development@localhost:5432/medical_rag"
    test_database_url: str = "postgresql+asyncpg://medical_rag:change-me-for-local-development@localhost:5432/medical_rag_test"
    api_cors_origins: list[str] = ["http://localhost:5173"]
    log_level: str = "INFO"
    embedding_provider: str = "siliconflow"
    embedding_api_base_url: str = "https://api.siliconflow.cn/v1/embeddings"
    embedding_api_key: str | None = None
    embedding_model: str = "Qwen/Qwen3-Embedding-8B"
    embedding_dimensions: int = 4096
    embedding_batch_size: int = 8
    embedding_timeout_seconds: float = 30.0
    vector_min_similarity: float = Field(default=0.75, ge=-1.0, le=1.0)
    source_registry_root: Path = REPOSITORY_ROOT / "source" / "_registry"
    source_registry_manifest_path: Path = REPOSITORY_ROOT / "docs" / "source-registry.json"
    source_pilot_manifest_path: Path = REPOSITORY_ROOT / "docs" / "source-pilots" / "clinicaltrials-v1.json"
    openfda_embedding_manifest_path: Path = (
        REPOSITORY_ROOT / "docs" / "source-pilots" / "openfda-controlled-pilot-v1.json"
    )

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
