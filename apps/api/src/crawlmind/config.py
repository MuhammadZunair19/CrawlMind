"""Validated application configuration."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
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
    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=5, ge=0, le=50)
    database_connect_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    max_manual_executions: int = Field(default=4, ge=1, le=32)
    max_execution_seconds: float = Field(default=300, gt=0, le=3600)
    max_job_pages: int = Field(default=100, ge=1, le=1000)
    max_job_crawl_depth: int = Field(default=5, ge=0, le=10)
    max_job_concurrency: int = Field(default=10, ge=1, le=50)
    max_export_records: int = Field(default=10_000, ge=1, le=100_000)
    max_export_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("database URL must use postgresql+asyncpg")
        return value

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
