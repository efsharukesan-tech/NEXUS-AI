from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

# NEXUS-AI/ (project root)
ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    app_name: str = "NEXUS AI"
    version: str = "0.1.0"
    database_url: str = f"sqlite:///{(ROOT / 'database' / 'nexus.db').as_posix()}"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
