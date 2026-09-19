from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "medical-evidence-api"
    app_environment: str = "development"
    database_url: str = "postgresql+asyncpg://medical_rag:change-me-for-local-development@localhost:5432/medical_rag"
    test_database_url: str = "postgresql+asyncpg://medical_rag:change-me-for-local-development@localhost:5432/medical_rag_test"
    api_cors_origins: list[str] = ["http://localhost:5173"]
    log_level: str = "INFO"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
