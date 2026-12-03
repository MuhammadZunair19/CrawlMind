"""Validated application configuration."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import unquote, urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from crawlmind.ai.policy import validate_model_name, validate_origin


class Settings(BaseSettings):
    """Environment-backed settings with secure production defaults."""

    model_config = SettingsConfigDict(
        env_prefix="CRAWLMIND_",
        env_file=".env",
        extra="ignore",
        case_sensitive=False,
        hide_input_in_errors=True,
    )

    env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    http_user_agent: str = "CrawlMind/0.1"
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
    broker_url: SecretStr | None = None
    worker_concurrency: int = Field(default=2, ge=1, le=32)
    worker_queues: str = "scraping,maintenance"
    worker_prefetch_multiplier: int = Field(default=1, ge=1, le=4)
    task_soft_time_limit_seconds: int = Field(default=330, ge=30, le=7200)
    task_time_limit_seconds: int = Field(default=360, ge=60, le=7500)
    broker_visibility_timeout_seconds: int = Field(default=420, ge=60, le=86400)
    maximum_execution_attempts: int = Field(default=3, ge=1, le=10)
    retry_base_delay_seconds: int = Field(default=5, ge=1, le=3600)
    retry_max_delay_seconds: int = Field(default=300, ge=1, le=86400)
    lease_duration_seconds: int = Field(default=90, ge=15, le=3600)
    heartbeat_interval_seconds: int = Field(default=15, ge=2, le=300)
    stale_reconciliation_interval_seconds: int = Field(default=30, ge=5, le=3600)
    schedule_polling_interval_seconds: int = Field(default=15, ge=5, le=300)
    minimum_schedule_interval_seconds: int = Field(default=60, ge=30, le=86400)
    max_schedules_per_job: int = Field(default=20, ge=1, le=100)
    max_schedule_occurrences_per_tick: int = Field(default=100, ge=1, le=1000)
    outbox_polling_interval_seconds: float = Field(default=1.0, ge=0.1, le=60)
    outbox_batch_size: int = Field(default=50, ge=1, le=500)
    outbox_publication_retry_limit: int = Field(default=10, ge=1, le=100)
    cancellation_polling_interval_seconds: float = Field(default=2.0, ge=0.25, le=30)
    worker_offline_after_seconds: int = Field(default=60, ge=10, le=3600)
    distributed_rate_limiting: bool = True

    ai_enabled: bool = False
    ai_provider: Literal["ollama"] = "ollama"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:4b"
    ai_timeout_seconds: float = Field(default=120, ge=1, le=600)
    ai_max_retries: int = Field(default=2, ge=0, le=4)
    ai_max_output_tokens: int = Field(default=2048, ge=128, le=8192)
    ai_max_context_tokens: int = Field(default=8192, ge=2048, le=32768)
    ai_temperature: float = Field(default=0, ge=0, le=1)
    ai_max_concurrency: int = Field(default=1, ge=1, le=4)
    ai_max_pending: int = Field(default=32, ge=1, le=500)
    ai_max_html_bytes: int = Field(default=200000, ge=1024, le=500000)
    ai_max_calls: int = Field(default=2, ge=1, le=4)
    embeddings_enabled: bool = False
    embedding_model: str = Field(default="sentence-transformers/all-MiniLM-L6-v2", max_length=160)
    embedding_model_directory: str | None = None
    embedding_model_version: str = Field(default="", max_length=120)
    embedding_device: str = Field(default="cpu", pattern=r"^(cpu|mps|cuda(:[0-9]+)?)$")
    embedding_dimensions: int = Field(default=384, ge=1, le=2000)
    embedding_batch_size: int = Field(default=8, ge=1, le=32)
    embedding_max_chars: int = Field(default=2000, ge=64, le=8000)
    semantic_dedup_enabled: bool = False
    semantic_similarity_threshold: float = Field(default=0.90, ge=0, le=1)
    recovery_timeout_seconds: int = Field(default=60, ge=5, le=180)
    recovery_max_pages: int = Field(default=4, ge=1, le=8)
    recovery_profile_retention_days: int = Field(default=30, ge=1, le=365)
    registration_enabled: bool = False
    auth_allowed_origins: str = "http://127.0.0.1:3000,http://localhost:3000"
    auth_secure_cookies: bool = False
    auth_session_hours: int = Field(default=12, ge=1, le=168)
    auth_minimum_password_length: int = Field(default=12, ge=12, le=64)
    auth_login_attempts_per_ip: int = Field(default=35, ge=1, le=500)
    auth_login_attempts_per_account: int = Field(default=8, ge=1, le=50)
    auth_registrations_per_ip: int = Field(default=8, ge=1, le=100)
    auth_requests_per_minute: int = Field(default=300, ge=30, le=5000)
    auth_audit_retention_days: int = Field(default=90, ge=7, le=365)
    max_jobs_per_user: int = Field(default=100, ge=1, le=2000)
    max_schedules_per_user: int = Field(default=100, ge=1, le=2000)
    max_active_runs_per_user: int = Field(default=10, ge=1, le=100)
    max_pending_ai_per_user: int = Field(default=5, ge=1, le=50)
    workflow_max_per_user: int = Field(default=50, ge=1, le=1000)
    workflow_max_nodes: int = Field(default=32, ge=2, le=100)
    workflow_max_edges: int = Field(default=80, ge=1, le=300)
    workflow_max_depth: int = Field(default=20, ge=2, le=100)
    workflow_max_active_runs: int = Field(default=5, ge=1, le=50)
    workflow_parallel_nodes: int = Field(default=4, ge=1, le=16)
    workflow_max_duration_seconds: int = Field(default=1800, ge=30, le=86400)
    workflow_node_timeout_seconds: int = Field(default=300, ge=5, le=3600)
    workflow_max_attempts: int = Field(default=3, ge=1, le=5)
    workflow_max_records: int = Field(default=1000, ge=1, le=10000)
    workflow_max_output_bytes: int = Field(default=1_000_000, ge=2048, le=10_000_000)
    workflow_output_retention_days: int = Field(default=7, ge=1, le=365)
    workflow_schedule_minimum_seconds: int = Field(default=300, ge=60, le=86400)
    notification_max_channels: int = Field(default=20, ge=1, le=100)
    notification_max_per_minute: int = Field(default=10, ge=1, le=120)
    notification_keys: SecretStr = SecretStr("")
    notification_allowed_hosts: str = ""
    retention_batch_size: int = Field(default=250, ge=1, le=2000)
    notification_detail_retention_days: int = Field(default=90, ge=1, le=3650)
    ai_request_retention_days: int = Field(default=30, ge=1, le=3650)
    worker_metadata_retention_days: int = Field(default=30, ge=7, le=365)
    metrics_enabled: bool = False
    metrics_token_file: Path | None = None
    metrics_token: SecretStr | None = Field(default=None, exclude=True)

    @field_validator("notification_keys")
    @classmethod
    def validate_notification_keys(cls, value: SecretStr) -> SecretStr:
        keys = [key.strip() for key in value.get_secret_value().split(",") if key.strip()]
        try:
            for key in keys:
                Fernet(key)
        except (ValueError, TypeError) as exc:
            raise ValueError("notification encryption keys must be valid Fernet keys") from exc
        return value

    @field_validator("ollama_base_url")
    @classmethod
    def local_ai_origin(cls, value: str) -> str:
        return validate_origin(value)

    @field_validator("ollama_model")
    @classmethod
    def local_ai_model(cls, value: str) -> str:
        return validate_model_name(value)

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("database URL must use postgresql+asyncpg")
        return value

    @field_validator("broker_url")
    @classmethod
    def validate_broker_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(("redis://", "rediss://")):
            raise ValueError("broker URL must use redis or rediss for Valkey compatibility")
        return value

    @model_validator(mode="after")
    def validate_automation_relationships(self) -> "Settings":
        if self.metrics_enabled:
            if self.metrics_token_file is not None:
                try:
                    value = self.metrics_token_file.read_text(encoding="utf-8").strip()
                except (OSError, UnicodeError):
                    raise ValueError("metrics token file cannot be read") from None
                self.metrics_token = SecretStr(value)
            value = self.metrics_token.get_secret_value() if self.metrics_token else ""
            if len(value) < 32 or not value.isascii() or not value.isalnum():
                raise ValueError("metrics require an alphanumeric bearer token of 32 characters")
        if not self.browser_origins:
            raise ValueError("configure at least one explicit browser origin")
        if self.env != "development" and not self.auth_secure_cookies:
            raise ValueError("secure session cookies are required outside development")
        for origin in self.browser_origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"https", "http"}
                or not parsed.hostname
                or parsed.username is not None
                or any(character in origin for character in "*?#")
                or parsed.path
                or (
                    parsed.scheme == "http"
                    and (
                        self.auth_secure_cookies
                        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                    )
                )
            ):
                raise ValueError(
                    "browser origins must be exact HTTPS origins or loopback development origins"
                )
        if self.env == "production":
            for label, url in (("database", self.database_url), ("broker", self.broker_url)):
                password = urlsplit(url.get_secret_value()).password if url else None
                if password is None or len(unquote(password)) < 32:
                    raise ValueError(f"production {label} credentials require a strong password")
        if self.heartbeat_interval_seconds >= self.lease_duration_seconds:
            raise ValueError("heartbeat interval must be shorter than lease duration")
        if self.task_soft_time_limit_seconds >= self.task_time_limit_seconds:
            raise ValueError("task soft time limit must be shorter than hard time limit")
        if self.broker_visibility_timeout_seconds <= self.task_time_limit_seconds:
            raise ValueError("broker visibility timeout must exceed task hard time limit")
        if self.retry_base_delay_seconds > self.retry_max_delay_seconds:
            raise ValueError("retry base delay cannot exceed retry maximum delay")
        if self.ai_max_output_tokens + 1024 > self.ai_max_context_tokens:
            raise ValueError("AI context must reserve at least 1024 tokens for input")
        if (self.ai_enabled or self.embeddings_enabled) and (
            self.ai_timeout_seconds >= self.task_soft_time_limit_seconds
        ):
            raise ValueError("AI deadline must be shorter than the Celery soft time limit")
        if self.semantic_dedup_enabled and not self.embeddings_enabled:
            raise ValueError("semantic suggestions require embeddings")
        if self.embeddings_enabled and not (
            self.embedding_model_directory and self.embedding_model_version.strip()
        ):
            raise ValueError("embeddings require a local snapshot directory and model revision")
        return self

    @property
    def browser_origins(self) -> frozenset[str]:
        return frozenset(
            value.strip() for value in self.auth_allowed_origins.split(",") if value.strip()
        )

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
