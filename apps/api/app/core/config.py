from functools import lru_cache
from pathlib import Path
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator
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
    generation_enabled: bool = False
    generation_provider: Literal["siliconflow"] = "siliconflow"
    generation_model: Literal["Qwen/Qwen3.5-35B-A3B"] = "Qwen/Qwen3.5-35B-A3B"
    generation_api_base_url: Literal["https://api.siliconflow.cn/v1"] = "https://api.siliconflow.cn/v1"
    generation_api_key: str = ""
    generation_timeout_seconds: float = Field(default=60.0, gt=0)
    generation_max_retries: int = Field(default=0, ge=0)
    generation_max_chunks: int = Field(default=5, gt=0)
    generation_max_input_tokens: int = Field(default=8000, gt=0)
    generation_max_output_tokens: int = Field(default=1000, gt=0)
    generation_monthly_budget_usd: Decimal = Field(default=Decimal("5.00"), gt=0)
    generation_max_request_cost_usd: Decimal = Field(default=Decimal("0.005"), gt=0)
    generation_max_concurrency: int = Field(default=1, gt=0)
    generation_tokenizer_artifact_dir: Path | None = None
    source_registry_root: Path = REPOSITORY_ROOT / "source" / "_registry"
    source_registry_manifest_path: Path = REPOSITORY_ROOT / "docs" / "source-registry.json"
    source_pilot_manifest_path: Path = REPOSITORY_ROOT / "docs" / "source-pilots" / "clinicaltrials-v1.json"
    openfda_embedding_manifest_path: Path = (
        REPOSITORY_ROOT / "docs" / "source-pilots" / "openfda-controlled-pilot-v1.json"
    )

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode="after")
    def validate_generation_configuration(self) -> "Settings":
        if self.generation_max_request_cost_usd > self.generation_monthly_budget_usd:
            raise ValueError("generation_max_request_cost_usd cannot exceed generation_monthly_budget_usd")
        if (
            self.generation_api_key.strip()
            and self.embedding_api_key
            and self.generation_api_key.strip() == self.embedding_api_key.strip()
        ):
            raise ValueError("generation_api_key must be distinct from embedding_api_key")
        return self

    @property
    def generation_available(self) -> bool:
        """Report whether the approved generation configuration is explicitly enabled and keyed."""
        return (
            self.generation_enabled
            and self.generation_provider == "siliconflow"
            and self.generation_model == "Qwen/Qwen3.5-35B-A3B"
            and bool(self.generation_api_key.strip())
            and self.generation_tokenizer_artifact_dir is not None
            and self.generation_tokenizer_artifact_dir.is_dir()
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
