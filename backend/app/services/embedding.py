from typing import Protocol

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import ProviderConfigurationError, ProviderResponseError
from app.services.provider_errors import model_error_message


class EmbeddingService(Protocol):
    model_name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OpenAICompatibleEmbeddingService:
    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not api_key:
            raise ProviderConfigurationError(
                "APP_EMBEDDING_API_KEY is required for the Embedding API"
            )
        if not model or not model.strip() or model == "your-embedding-model":
            raise ProviderConfigurationError(
                "APP_EMBEDDING_MODEL must name a real embedding model"
            )
        self.model_name = model
        self._base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            response = self._client.post(
                f"{self._base_url}/embeddings",
                headers=self._headers,
                json={"model": self.model_name, "input": texts},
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
                    "Embedding",
                    status_code=exc.response.status_code,
                    code=str(error.get("code") or ""),
                    message=str(error.get("message") or ""),
                )
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderResponseError(
                f"Embedding API request failed: {type(exc).__name__}"
            ) from exc
        try:
            items = sorted(response.json()["data"], key=lambda item: item["index"])
            raw_embeddings = [item["embedding"] for item in items]
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderResponseError("Embedding API response has an invalid data field") from exc
        if len(raw_embeddings) != len(texts) or any(
            not isinstance(item, list) for item in raw_embeddings
        ):
            raise ProviderResponseError("Embedding API returned an unexpected vector count")
        try:
            return [[float(value) for value in embedding] for embedding in raw_embeddings]
        except (TypeError, ValueError) as exc:
            raise ProviderResponseError("Embedding API returned a non-numeric vector") from exc


def get_embedding_service(settings: Settings | None = None) -> EmbeddingService:
    settings = settings or get_settings()
    if settings.app_embedding_provider == "mock":
        raise ProviderConfigurationError(
            "APP_EMBEDDING_PROVIDER=mock is no longer supported; configure a real provider or "
            "leave it empty to disable the capability"
        )
    if settings.app_embedding_provider == "openai_compatible":
        api_key = (
            settings.app_embedding_api_key.get_secret_value()
            if settings.app_embedding_api_key
            else ""
        )
        return OpenAICompatibleEmbeddingService(
            base_url=settings.app_embedding_base_url,
            api_key=api_key,
            model=settings.app_embedding_model,
            timeout_seconds=settings.app_embedding_timeout_seconds,
        )
    if not settings.app_embedding_provider:
        raise ProviderConfigurationError(
            "APP_EMBEDDING_PROVIDER is empty; the embedding capability is disabled"
        )
    raise ProviderConfigurationError(
        f"Unsupported APP_EMBEDDING_PROVIDER: {settings.app_embedding_provider}"
    )
