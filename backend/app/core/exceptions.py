class TaskNotFoundError(LookupError):
    """Raised when a content task cannot be found."""


class InvalidTaskTransitionError(ValueError):
    """Raised when a task cannot move to the requested status."""


class ProviderConfigurationError(RuntimeError):
    """Raised when an external model provider is enabled without valid settings."""


class ProviderResponseError(RuntimeError):
    """Raised when an external model provider returns an unusable response."""


class ProviderRateLimitError(ProviderResponseError):
    """A retryable provider throttle (HTTP 429 / Throttling.RateQuota)."""

    def __init__(
        self,
        message: str,
        *,
        retry_after_seconds: float | None = None,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds
        self.status_code = status_code
        self.code = code
