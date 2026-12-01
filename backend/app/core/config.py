from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    app_name: str = "Enterprise Data Onboarding Workbench"
    app_env: str = "development"
    api_prefix: str = "/api/v1"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://edow:edow_dev_pwd@localhost:5432/edow"
    db_echo: bool = False

    auth_secret: str = "dev-secret-change-me"
    auth_token_ttl_hours: int = 12

    storage_dir: str = str(BASE_DIR / "storage")
    max_upload_mb: int = 50
    allowed_extensions: tuple[str, ...] = (".xlsx", ".xlsm", ".csv", ".json")
    preview_limit: int = 50

    # AI
    ai_provider: str = "heuristic"  # heuristic | deepseek | qwen | openai_compatible
    ai_api_key: str = ""
    ai_base_url: str = ""
    ai_model: str = ""
    ai_timeout_seconds: float = 20.0
    ai_max_retries: int = 2
    ai_temperature: float = 0.0
    ai_confidence_threshold: float = 0.75
    ai_max_samples: int = 5
    prompt_version: str = "mapping-v1.2.0"

    # security / demo
    mask_sensitive: bool = True
    allow_fault_injection: bool = True
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    @property
    def storage_path(self) -> Path:
        p = Path(self.storage_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def ai_enabled(self) -> bool:
        return self.ai_provider in {"deepseek", "qwen", "openai_compatible"} and bool(self.ai_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    get_settings.cache_clear()


settings = get_settings()

if settings.app_env == "production" and settings.auth_secret == "dev-secret-change-me":
    raise RuntimeError("Refusing to start in production with default AUTH_SECRET")
if settings.app_env == "production" and settings.auth_secret.startswith("dev-"):
    raise RuntimeError("Refusing to start in production with development AUTH_SECRET")
# tests may point storage elsewhere before import
os.makedirs(settings.storage_dir, exist_ok=True)
