import json
import re
from typing import Protocol

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import ProviderConfigurationError, ProviderResponseError
from app.services.provider_errors import model_error_message


class LLMService(Protocol):
    provider_name: str
    model_name: str

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> dict: ...


def _extract_json(content: str) -> dict:
    normalized = content.strip()
    fenced_match = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", normalized, flags=re.DOTALL)
    if fenced_match:
        normalized = fenced_match.group(1)
    try:
        value = json.loads(normalized)
    except json.JSONDecodeError as exc:
        start = normalized.find("{")
        end = normalized.rfind("}")
        if start < 0 or end <= start:
            raise ProviderResponseError("LLM response did not contain a JSON object") from exc
        try:
            value = json.loads(normalized[start : end + 1])
        except json.JSONDecodeError as nested_exc:
            raise ProviderResponseError("LLM response contained invalid JSON") from nested_exc
    if not isinstance(value, dict):
        raise ProviderResponseError("LLM response JSON must be an object")
    return value


class OpenAICompatibleLLMService:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        provider_name: str = "openai_compatible",
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ProviderConfigurationError("APP_LLM_API_KEY is required for the LLM API")
        if not model or not model.strip() or model == "your-chat-model":
            raise ProviderConfigurationError("APP_LLM_MODEL must name a real chat model")
        self.provider_name = provider_name
        self.model_name = model
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
    ) -> dict:
        try:
            response = self._client.post(
                f"{self._base_url}/chat/completions",
                headers=self._headers,
                json={
                    "model": self.model_name,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.4,
                    "response_format": {"type": "json_object"},
                },
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            try:
                error = exc.response.json().get("error", {})
            except (ValueError, AttributeError):
                error = {}
            if not isinstance(error, dict):
                error = {}
            raise ProviderResponseError(
                model_error_message(
                    "LLM",
                    status_code=exc.response.status_code,
                    code=str(error.get("code") or ""),
                    message=str(error.get("message") or ""),
                )
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderResponseError(f"LLM API request failed: {type(exc).__name__}") from exc

        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderResponseError("LLM API response is missing message content") from exc
        if not isinstance(content, str):
            raise ProviderResponseError("LLM API message content must be text")
        return _extract_json(content)


def get_llm_service(settings: Settings | None = None) -> LLMService:
    settings = settings or get_settings()
    if settings.app_llm_provider == "mock":
        raise ProviderConfigurationError(
            "APP_LLM_PROVIDER=mock is no longer supported; configure a real provider or "
            "leave it empty to disable the capability"
        )
    if settings.app_llm_provider in {"deepseek", "openai_compatible"}:
        api_key = (
            settings.app_llm_api_key.get_secret_value() if settings.app_llm_api_key else ""
        )
        return OpenAICompatibleLLMService(
            base_url=settings.app_llm_base_url,
            api_key=api_key,
            model=settings.app_llm_model,
            provider_name=settings.app_llm_provider,
            timeout_seconds=settings.app_llm_timeout_seconds,
        )
    if not settings.app_llm_provider:
        raise ProviderConfigurationError(
            "APP_LLM_PROVIDER is empty; the LLM capability is disabled"
        )
    raise ProviderConfigurationError(
        f"Unsupported APP_LLM_PROVIDER: {settings.app_llm_provider}"
    )
