"""The only module that talks to OpenAI. The API key never leaves the backend."""
import logging
from contextlib import contextmanager
from functools import lru_cache
from typing import Any, Optional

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


@contextmanager
def _mapped_errors(model: str):
    """Turn raw OpenAI SDK errors into friendly AIServiceError messages."""
    try:
        yield
    except openai.APITimeoutError:  # must come before APIConnectionError
        raise AIServiceError("OpenAI took too long to respond. Try again.", 504, "timeout") from None
    except openai.APIConnectionError:
        raise AIServiceError("Cannot reach OpenAI. Check your internet connection.", 503, "network") from None
    except (openai.AuthenticationError, openai.PermissionDeniedError):
        raise AIServiceError("OpenAI rejected the API key. Check OPENAI_API_KEY.", 502, "auth") from None
    except openai.RateLimitError:
        raise AIServiceError("OpenAI rate limit or quota reached. Wait a bit or check billing.", 429, "rate_limit") from None
    except openai.NotFoundError:
        raise AIServiceError(f"Model '{model}' was not found. Check OPENAI_MODEL.", 400, "model_not_found") from None
    except openai.BadRequestError as e:
        raise AIServiceError(f"OpenAI rejected the request: {getattr(e, 'message', 'bad request')}", 400, "bad_request") from None
    except openai.APIStatusError as e:
        log.warning("OpenAI status error %s", e.status_code)
        raise AIServiceError("OpenAI had a server problem. Try again shortly.", 502, "upstream") from None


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
            raise AIServiceError("OPENAI_API_KEY", 503, "no_api_key")
        if self._client is None:
            self._client = OpenAI(
                api_key=self.settings.openai_api_key.get_secret_value(),
                base_url="https://api.groq.com/openai/v1",
                timeout=self.settings.openai_timeout_seconds,
                max_retries=self.settings.openai_max_retries,  # SDK retries 429/5xx/timeouts with backoff
                http_client=self._http_client,)
            
        return self._client

    def _model(self, model: Optional[str]) -> str:
        model = model or self.settings.openai_model
        if not model:
            raise AIServiceError("OPENAI_MODEL is not set in your .env file.", 503, "no_model")
        return model

    def complete(self, messages: list[dict], model: Optional[str] = None) -> str:
        """Plain text reply (Step 1)."""
        model = self._model(model)
        client = self._get_client()
        with _mapped_errors(model):
            res = client.chat.completions.create(model=model, messages=messages)
        text = (res.choices[0].message.content or "").strip() if res.choices else ""
        if not text:
            raise AIServiceError("OpenAI returned an empty reply.", 502, "empty")
        return text

    def complete_with_tools(self, messages: list[dict], tools: list[dict], model: Optional[str] = None) -> Any:
        """Step 2: returns the assistant message (may contain tool_calls)."""
        model = self._model(model)
        client = self._get_client()
        kwargs: dict = {"model": model, "messages": messages}
        if tools:
            kwargs["tools"] = tools
        with _mapped_errors(model):
            res = client.chat.completions.create(**kwargs)
        if not res.choices:
            raise AIServiceError("OpenAI returned an empty reply.", 502, "empty")
        return res.choices[0].message


@lru_cache
def get_ai_service() -> OpenAIService:
    return OpenAIService()
