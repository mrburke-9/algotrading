"""Konfiguracja aplikacji: sekrety z pliku .env, walidowane przy starcie."""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    db_host: str = "localhost"
    db_port: int = 5432
    fred_api_key: SecretStr | None = None
    dashboard_db_password: SecretStr | None = None


settings = Settings()
