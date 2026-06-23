"""Engine configuration, overridable via ``AGENTORCH_`` environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Global orchestration limits and retry policy."""

    model_config = SettingsConfigDict(
        env_prefix="AGENTORCH_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Concurrency
    global_max_concurrent_runs: int = 8

    # Budget guardrails (cents). None disables the global cap.
    global_monthly_budget_cents: float | None = None

    # Retry policy
    default_max_attempts: int = 3
    retry_base_delay_seconds: float = 2.0

    # Default model for agents that don't specify one.
    default_model: str = "claude-opus-4-8"

    log_level: str = "INFO"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide cached settings."""
    return Settings()
