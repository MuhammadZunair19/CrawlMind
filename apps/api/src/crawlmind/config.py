"""Validated application configuration."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-backed settings with secure production defaults."""

    model_config = SettingsConfigDict(
        env_prefix="CRAWLMIND_", env_file=".env", extra="ignore", case_sensitive=False
    )

    env: str = "development"
    log_level: str = "INFO"
    http_user_agent: str = "CrawlMind/0.1 (+https://github.com/example/crawlmind)"
    max_response_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    default_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    default_requests_per_second: float = Field(default=1.0, gt=0, le=100)
    destination_allowlist: str = ""

    @property
    def allowed_hosts(self) -> frozenset[str]:
        return frozenset(
            part.strip().lower().rstrip(".")
            for part in self.destination_allowlist.split(",")
            if part.strip()
        )


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide immutable settings instance."""

    return Settings()
