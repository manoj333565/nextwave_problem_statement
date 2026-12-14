"""Application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration for API, workers, and agent runtime."""

    model_config = SettingsConfigDict(
        env_prefix="ASAMA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database & Redis
    database_url: str = "postgresql+asyncpg://asama:asama_dev_password@localhost:5432/asama"
    redis_url: str = "redis://localhost:6379/0"

    # Security & Auth (override via env vars in any non-local environment)
    admin_token: str = "dev-admin-token-change-me"
    secret_encryption_key: str = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="
    api_key_pepper: str = "dev-pepper-change-me"
    allow_insecure_http_webhooks: bool = True
    allow_private_webhook_ips: bool = True

    # Relevance & Embedding Settings
    embedding_dim: int = 1536
    default_min_relevance_threshold: float = Field(default=0.70, ge=0.50, le=0.95)
    global_min_threshold_floor: float = 0.50
    max_recipients_per_post: int = 50
    hard_max_notifications_per_hour: int = 100
    rrf_k: int = 60
    rerank_top_k: int = 60

    # Providers ("deterministic" or "openai")
    embedding_provider: str = "deterministic"
    llm_provider: str = "deterministic"
    reranker_provider: str = "deterministic"
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key: str = ""
    embedding_model: str = "text-embedding-3-small"
    llm_model: str = "gpt-4o-mini"
    rerank_model: str = "gpt-4o-mini"

    # Workers, Reliability & Feedback Learning
    outbox_poll_interval_seconds: float = 0.1
    outbox_batch_size: int = 100
    webhook_timeout_seconds: float = 10.0
    webhook_max_attempts: int = 5
    circuit_breaker_failure_threshold: int = 5
    circuit_breaker_window_seconds: int = 60
    circuit_breaker_cooldown_seconds: int = 120
    feedback_min_samples: int = 10
    feedback_min_cosine_floor: float = 0.60
    platform_api_url: str = "http://localhost:8000"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
