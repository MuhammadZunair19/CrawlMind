"""Public Phase 2 request and response schemas."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from crawlmind.recovery.schemas import RecoveryPolicy
from crawlmind.scraping.models import ExtractionSchema, RenderMode


class SortOrder(StrEnum):
    ASC = "asc"
    DESC = "desc"


class PaginationConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    link_selector: str = Field(default="a[rel='next']", min_length=1, max_length=2000)
    max_pages: int = Field(default=1, ge=1, le=1000)
    crawl_depth: int = Field(default=0, ge=0, le=10)
    same_domain: bool = True


class FieldFormat(StrEnum):
    TEXT = "text"
    MONEY = "money"
    DATE = "date"
    DATETIME = "datetime"
    URL = "url"


class JobExecutionConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    render_mode: RenderMode = RenderMode.AUTO
    pagination: PaginationConfiguration = Field(default_factory=PaginationConfiguration)
    request_timeout_seconds: float = Field(default=30, gt=0, le=300)
    retry_limit: int = Field(default=2, ge=0, le=5)
    requests_per_second: float = Field(default=1, gt=0, le=100)
    concurrency_limit: int = Field(default=1, ge=1, le=50)
    destination_allowlist: list[str] = Field(default_factory=list, max_length=100)
    identity_fields: list[str] = Field(default_factory=list, max_length=20)
    field_formats: dict[str, FieldFormat] = Field(default_factory=dict)
    record_container: str | None = Field(default=None, min_length=1, max_length=160)
    extraction_strategy: Literal["deterministic", "ai", "hybrid"] = "deterministic"
    ai_fields: list[str] = Field(default_factory=list, max_length=20)
    ai_allow_fallback: bool = False

    @field_validator("destination_allowlist")
    @classmethod
    def normalize_hostnames(cls, values: list[str]) -> list[str]:
        normalized: list[str] = []
        for value in values:
            host = value.strip().lower().rstrip(".")
            if not host or "://" in host or "/" in host or "@" in host:
                raise ValueError("destination allowlist entries must be hostnames")
            try:
                host = host.encode("idna").decode("ascii")
            except UnicodeError as exc:
                raise ValueError("destination allowlist contains invalid IDNA") from exc
            normalized.append(host)
        if len(normalized) != len(set(normalized)):
            raise ValueError("destination allowlist entries must be unique")
        return normalized

    @field_validator("identity_fields")
    @classmethod
    def unique_identity_fields(cls, values: list[str]) -> list[str]:
        if len(values) != len(set(values)):
            raise ValueError("identity fields must be unique")
        return values


class JobCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    target_url: HttpUrl
    enabled: bool = True
    configuration: JobExecutionConfiguration = Field(default_factory=JobExecutionConfiguration)
    extraction_schema: ExtractionSchema
    recovery_policy: RecoveryPolicy | None = None

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("job name cannot be blank")
        return cleaned

    @model_validator(mode="after")
    def fields_exist_in_schema(self) -> "JobCreate":
        fields = {field.name: field for field in self.extraction_schema.fields}
        names = set(fields)
        missing = (
            set(self.configuration.identity_fields)
            | set(self.configuration.field_formats)
            | set(self.configuration.ai_fields)
        ) - names
        if missing:
            raise ValueError(
                f"configuration references unknown extraction fields: {sorted(missing)}"
            )
        unreliable = [
            name
            for name in self.configuration.identity_fields
            if not fields[name].required or fields[name].multiple
        ]
        if unreliable:
            raise ValueError(
                f"identity fields must be required and single-valued: {sorted(unreliable)}"
            )
        configuration = self.configuration
        if configuration.extraction_strategy == "hybrid" and not configuration.ai_fields:
            raise ValueError("hybrid extraction requires explicit AI field permissions")
        if configuration.extraction_strategy != "hybrid" and (
            configuration.ai_fields or configuration.ai_allow_fallback
        ):
            raise ValueError("AI field permissions and fallback are hybrid settings")
        if len(set(configuration.ai_fields)) != len(configuration.ai_fields):
            raise ValueError("AI field permissions must be unique")
        if configuration.extraction_strategy != "deterministic" and len(fields) > 20:
            raise ValueError("AI jobs support at most 20 fields")
        return self


class JobPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    target_url: HttpUrl | None = None
    enabled: bool | None = None
    configuration: JobExecutionConfiguration | None = None
    extraction_schema: ExtractionSchema | None = None
    recovery_policy: RecoveryPolicy | None = None

    @field_validator("name")
    @classmethod
    def nonblank_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("job name cannot be blank")
        return cleaned


class JobVersionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    version_number: int
    configuration: dict[str, Any]
    extraction_schema: dict[str, Any]
    configuration_hash: str
    recovery_provenance: dict[str, Any] | None = None
    created_at: datetime


class JobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    description: str | None
    target_url: str
    enabled: bool
    current_version: int
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None
    latest_run_id: UUID | None = None
    latest_run_status: str | None = None
    last_execution_at: datetime | None = None
    record_count: int | None = None
    recovery_mode: str | None = None
    render_mode: str | None = None
    extraction_strategy: str | None = None


class RunResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    job_version_id: UUID
    configuration_version: int | None = None
    status: str
    trigger_type: str
    started_at: datetime | None
    finished_at: datetime | None
    duration_ms: int | None
    pages_processed: int
    records_extracted: int
    records_inserted: int
    duplicates_skipped: int
    error_code: str | None
    error_message: str | None
    recovery_diagnostic: dict[str, Any] | None = None
    queued_at: datetime | None
    cancellation_requested_at: datetime | None
    retry_count: int
    maximum_attempts: int
    active_attempt_id: UUID | None
    execution_generation: int
    retry_reason: str | None
    next_retry_at: datetime | None
    correlation_id: str
    created_at: datetime
    updated_at: datetime


class RecordResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    first_seen_run_id: UUID
    last_seen_run_id: UUID
    source_url: str
    canonical_source_url: str
    record_key: str
    content_hash: str
    data: dict[str, Any]
    extraction_evidence: dict[str, Any]
    schema_version: int
    first_seen_at: datetime
    last_seen_at: datetime


class PageMeta(BaseModel):
    page: int
    page_size: int
    total: int


class JobPage(PageMeta):
    items: list[JobResponse]


class RunPage(PageMeta):
    items: list[RunResponse]


class RecordPage(PageMeta):
    items: list[RecordResponse]


class ExportFormat(StrEnum):
    CSV = "csv"
    JSON = "json"


JobSortField = Literal["created_at", "updated_at", "name"]
RunSortField = Literal["created_at", "started_at", "status"]
RecordSortField = Literal["first_seen_at", "last_seen_at", "source_url"]
