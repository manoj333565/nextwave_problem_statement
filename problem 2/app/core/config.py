"""Application configuration managed via Pydantic settings."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProviderType = Literal["gemini", "ollama", "mock"]
PrivacyMode = Literal["strict", "standard"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

_PLACEHOLDER_KEYS = frozenset({"", "your_gemini_api_key_here", "changeme", "placeholder"})


class Settings(BaseSettings):
    """Validated runtime configuration for HardwareGPT."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    llm_provider: LLMProviderType = Field(
        default="gemini",
        validation_alias="HARDWAREGPT_LLM_PROVIDER",
    )
    gemini_api_key: SecretStr | None = Field(
        default=None,
        validation_alias="GEMINI_API_KEY",
    )
    gemini_model: str = Field(
        default="gemini-2.5-flash",
        validation_alias="GEMINI_MODEL",
    )
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        validation_alias="OLLAMA_BASE_URL",
    )
    ollama_model: str = Field(
        default="llama3.1:8b",
        validation_alias="OLLAMA_MODEL",
    )
    privacy_mode: PrivacyMode = Field(
        default="strict",
        validation_alias="HARDWAREGPT_PRIVACY_MODE",
    )
    command_timeout_sec: float = Field(
        default=5.0,
        ge=0.5,
        le=15.0,
        validation_alias="HARDWAREGPT_COMMAND_TIMEOUT_SEC",
    )
    max_output_bytes: int = Field(
        default=262_144,
        ge=4_096,
        le=2_097_152,
        validation_alias="HARDWAREGPT_MAX_OUTPUT_BYTES",
    )
    dynamic_cache_ttl_sec: int = Field(
        default=60,
        ge=0,
        le=3_600,
        validation_alias="HARDWAREGPT_DYNAMIC_CACHE_TTL_SEC",
    )
    static_cache_ttl_sec: int = Field(
        default=300,
        ge=0,
        le=86_400,
        validation_alias="HARDWAREGPT_STATIC_CACHE_TTL_SEC",
    )
    log_level: LogLevel = Field(
        default="INFO",
        validation_alias="HARDWAREGPT_LOG_LEVEL",
    )
    log_json: bool = Field(
        default=False,
        validation_alias="HARDWAREGPT_LOG_JSON",
    )

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper()
        return value

    def has_valid_gemini_key(self) -> bool:
        """Return True when a non-placeholder Gemini API key is configured."""
        if self.gemini_api_key is None:
            return False
        raw = self.gemini_api_key.get_secret_value().strip()
        return raw.lower() not in _PLACEHOLDER_KEYS and len(raw) >= 10


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings loaded from environment / .env."""
    return Settings()
