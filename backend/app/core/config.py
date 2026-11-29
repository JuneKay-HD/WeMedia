from functools import lru_cache

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AI Content Agent"
    app_env: str = "development"
    app_debug: bool = True
    app_api_prefix: str = "/api/v1"
    app_cors_origins: list[str] = ["http://localhost:5173"]
    app_database_url: str = "sqlite:///../data/ai_content_agent.db"
    # An empty provider means the capability is disabled. Explicit ``mock`` or
    # unknown provider names are configuration errors raised at call time.
    app_llm_provider: str = ""
    app_llm_base_url: str = "https://api.deepseek.com"
    app_llm_api_key: SecretStr | None = None
    app_llm_model: str = "deepseek-flash"
    app_llm_timeout_seconds: float = 60.0

    app_embedding_provider: str = ""
    app_embedding_base_url: str = "https://your-embedding-provider.example/v1"
    app_embedding_api_key: SecretStr | None = None
    app_embedding_model: str = "your-embedding-model"
    app_embedding_timeout_seconds: float = 60.0

    app_rag_top_k: int = 5
    app_rag_chunk_size: int = 800
    app_rag_chunk_overlap: int = 120

    app_output_dir: str = "../data/output"
    app_tts_provider: str = ""
    dashscope_api_key: SecretStr | None = None
    app_dashscope_base_url: str = "https://dashscope.aliyuncs.com/api/v1"
    app_tts_model: str = "qwen3-tts-flash"
    app_tts_base_url: str = "http://localhost:50000"
    app_tts_api_key: SecretStr | None = None
    app_tts_voice: str = "Cherry"
    app_tts_language: str = "Chinese"
    app_tts_sample_rate: int = 24_000
    app_tts_timeout_seconds: float = 180.0
    # Per-shot first frames (text to image). Empty means the capability is
    # disabled and the shot pipeline cannot run.
    app_image_provider: str = ""
    app_image_model: str = "qwen-image-3.0"
    # Explicit "宽*高"; empty falls back to a size derived from APP_VIDEO_RATIO.
    app_image_size: str = ""
    app_image_prompt_extend: bool = True
    app_image_watermark: bool = False
    app_image_timeout_seconds: float = 180.0
    app_image_max_attempts: int = 2
    app_image_max_concurrency: int = 2

    app_video_provider: str = ""
    app_video_model: str = "wan3.0-video-prime"
    app_video_resolution: str = "480P"
    app_video_ratio: str = "16:9"
    app_video_duration_seconds: int = 5
    # Bounds of one image-to-video clip; per-shot narration durations are
    # clamped into this range and overflow is merged into neighbouring shots.
    app_video_min_duration_seconds: int = 2
    app_video_max_duration_seconds: int = 10
    app_video_max_attempts: int = 2
    app_video_max_concurrency: int = 2
    app_video_prompt_extend: bool = True
    app_video_watermark: bool = False
    app_ffmpeg_binary: str = "ffmpeg"
    # Empty means: look next to APP_FFMPEG_BINARY, then on PATH.
    app_ffprobe_binary: str = ""
    app_video_width: int = 1280
    app_video_height: int = 720
    app_video_fps: int = 30
    app_video_timeout_seconds: float = 600.0

    # Authentication and at-rest credential encryption.
    app_session_ttl_hours: int = 72
    # HMAC secret for inbound platform webhooks (unsigned requests are 401).
    app_webhook_secret: str = ""
    # Maximum accepted age of a webhook event timestamp (anti-replay).
    app_webhook_tolerance_seconds: int = 300
    # Comma-separated Fernet keys (first encrypts, all decrypt). Stored as a
    # plain string because pydantic-settings JSON-parses list env vars.
    app_credential_keys: str = ""

    # Queueing and scheduling. An empty broker URL keeps the single-process
    # fallback (BackgroundTasks + in-process relay); a redis:// URL switches
    # API dispatch to the transactional outbox consumed by Celery workers.
    app_broker_url: str = ""
    app_result_backend: str = ""
    app_scheduler_poll_seconds: int = 5
    app_worker_default_queue: str = "content"

    @property
    def credential_keys(self) -> list[str]:
        return [key.strip() for key in self.app_credential_keys.split(",") if key.strip()]

    model_config = SettingsConfigDict(
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("app_api_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith("/"):
            value = f"/{value}"
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_rag_settings(self) -> "Settings":
        if self.app_rag_chunk_overlap >= self.app_rag_chunk_size:
            raise ValueError("APP_RAG_CHUNK_OVERLAP must be smaller than APP_RAG_CHUNK_SIZE")
        if not 2 <= self.app_video_duration_seconds <= 30:
            raise ValueError("APP_VIDEO_DURATION_SECONDS must be between 2 and 30")
        if not 2 <= self.app_video_min_duration_seconds <= 30:
            raise ValueError("APP_VIDEO_MIN_DURATION_SECONDS must be between 2 and 30")
        if not 2 <= self.app_video_max_duration_seconds <= 30:
            raise ValueError("APP_VIDEO_MAX_DURATION_SECONDS must be between 2 and 30")
        if self.app_video_min_duration_seconds > self.app_video_max_duration_seconds:
            raise ValueError(
                "APP_VIDEO_MIN_DURATION_SECONDS must not exceed "
                "APP_VIDEO_MAX_DURATION_SECONDS"
            )
        if self.app_image_max_attempts < 1 or self.app_video_max_attempts < 1:
            raise ValueError("APP_IMAGE_MAX_ATTEMPTS and APP_VIDEO_MAX_ATTEMPTS must be >= 1")
        if self.app_image_max_concurrency < 1 or self.app_video_max_concurrency < 1:
            raise ValueError(
                "APP_IMAGE_MAX_CONCURRENCY and APP_VIDEO_MAX_CONCURRENCY must be >= 1"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
