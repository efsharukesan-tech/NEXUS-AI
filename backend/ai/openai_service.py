"""The only module that talks to OpenAI. The API key never leaves the backend."""
import logging
from functools import lru_cache
from typing import Optional

import httpx
import openai
from openai import OpenAI

from app.ai.ai_settings import AISettings

log = logging.getLogger("nexus.ai")


class AIServiceError(Exception):
    """Friendly error with an HTTP status the routes can return."""

    def __init__(self, message: str, status_code: int = 500, code: str = "ai_error"):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.code = code


class OpenAIService:
    def __init__(self, settings: Optional[AISettings] = None, http_client: Optional[httpx.Client] = None):
        self.settings = settings or AISettings()
        self._http_client = http_client  # only used by tests
        self._client: Optional[OpenAI] = None

    @property
    def configured(self) -> bool:
        return bool(self.settings.openai_api_key and self.settings.openai_model)

    def _get_client(self) -> OpenAI:
        if not self.settings.openai_api_key:
            raise AIServiceError("OPENAI_API_KEY is not set in your .env file.", 503, "not_configured")
        if self._client is None:
            self._client = OpenAI(
                api_key=self.settings.openai_api_key.get_secret_value(),
                timeout=self.settings.openai_timeout_seconds,
                max_retries=self.settings.openai_max_retries,  # SDK retries 429/5xx/timeouts with backoff
                http_client=self._http_client,
            )
        return self._client

    def complete(self, messages: list[dict], model: Optional[str] = None) -> str:
        model = model or self.settings.openai_model
        if not model:
            raise AIServiceError("OPENAI_MODEL is not set in your .env file.", 503, "no_model")
        client = self._get_client()
        try:
            res = client.chat.completions.create(model=model, messages=messages)
        except openai.APITimeoutError:  # must come before APIConnectionError
            raise AIServiceError("OpenAI took too long to respond. Try again.", 504, "timeout")
        except openai.APIConnectionError:
            raise AIServiceError("Cannot reach OpenAI. Check your internet connection.", 503, "network")
        except (openai.AuthenticationError, openai.PermissionDeniedError):
            raise AIServiceError("OpenAI rejected the API key. Check OPENAI_API_KEY.", 502, "auth")
        except openai.RateLimitError:
            raise AIServiceError("OpenAI rate limit or quota reached. Wait a bit or check billing.", 429, "rate_limit")
        except openai.NotFoundError:
            raise AIServiceError(f"Model '{model}' was not found. Check OPENAI_MODEL.", 400, "model_not_found")
        except openai.BadRequestError as e:
            raise AIServiceError(f"OpenAI rejected the request: {getattr(e, 'message', 'bad request')}", 400, "bad_request")
        except openai.APIStatusError as e:
            log.warning("OpenAI status error %s", e.status_code)
            raise AIServiceError("OpenAI had a server problem. Try again shortly.", 502, "upstream")

        text = (res.choices[0].message.content or "").strip() if res.choices else ""
        if not text:
            raise AIServiceError("OpenAI returned an empty reply.", 502, "empty")
        return text


@lru_cache
def get_ai_service() -> OpenAIService:
    return OpenAIService()
