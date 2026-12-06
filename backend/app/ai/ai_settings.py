"""AI settings. Separate file so your existing config.py stays untouched."""
from pathlib import Path
from typing import Optional

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]  # NEXUS-AI/


class AISettings(BaseSettings):
    openai_api_key: Optional[SecretStr] = None
    openai_model: Optional[str] = None
    openai_timeout_seconds: float = 30.0
    openai_max_retries: int = 2

    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")
