"""Typed schedule API schemas and cron validation."""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from croniter import croniter  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class OverlapPolicy(StrEnum):
    SKIP = "skip"


class MisfirePolicy(StrEnum):
    SKIP = "skip"
    COALESCE = "coalesce"


def next_cron_time(expression: str, timezone: str, after: datetime) -> datetime:
    zone = ZoneInfo(timezone)
    base = after.astimezone(zone)
    result: datetime = croniter(expression, base).get_next(datetime)
    if result.tzinfo is None:
        result = result.replace(tzinfo=zone)
    return result.astimezone(UTC)


class ScheduleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: UUID
    name: str = Field(min_length=1, max_length=200)
    cron_expression: str = Field(min_length=5, max_length=100)
    timezone: str = Field(default="UTC", min_length=1, max_length=100)
    enabled: bool = True
    overlap_policy: OverlapPolicy = OverlapPolicy.SKIP
    misfire_policy: MisfirePolicy = MisfirePolicy.SKIP
    misfire_grace_seconds: int = Field(default=300, ge=0, le=86400)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("schedule name cannot be blank")
        return value

    @field_validator("cron_expression")
    @classmethod
    def valid_cron(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value.split()) != 5 or not croniter.is_valid(value):
            raise ValueError("a valid five-field cron expression is required")
        return value

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("timezone must be a valid IANA identifier") from exc
        return value


class SchedulePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    cron_expression: str | None = Field(default=None, min_length=5, max_length=100)
    timezone: str | None = Field(default=None, min_length=1, max_length=100)
    overlap_policy: OverlapPolicy | None = None
    misfire_policy: MisfirePolicy | None = None
    misfire_grace_seconds: int | None = Field(default=None, ge=0, le=86400)

    @model_validator(mode="after")
    def validate_values(self) -> "SchedulePatch":
        if self.name is not None:
            self.name = ScheduleCreate.clean_name(self.name)
        if self.cron_expression is not None:
            self.cron_expression = ScheduleCreate.valid_cron(self.cron_expression)
        if self.timezone is not None:
            self.timezone = ScheduleCreate.valid_timezone(self.timezone)
        return self


class SchedulePreview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    cron_expression: str = Field(min_length=5, max_length=100)
    timezone: str = Field(default="UTC", min_length=1, max_length=100)

    @model_validator(mode="after")
    def validate_values(self) -> "SchedulePreview":
        self.cron_expression = ScheduleCreate.valid_cron(self.cron_expression)
        self.timezone = ScheduleCreate.valid_timezone(self.timezone)
        return self


class SchedulePreviewResponse(BaseModel):
    next_run_at: datetime
    following_run_at: datetime


class ScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    job_id: UUID
    name: str
    cron_expression: str
    timezone: str
    enabled: bool
    overlap_policy: str
    misfire_policy: str
    misfire_grace_seconds: int
    next_run_at: datetime | None
    last_run_at: datetime | None
    last_run_id: UUID | None
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class OccurrenceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    schedule_id: UUID
    scheduled_for: datetime
    status: str
    run_id: UUID | None
    reason: str | None
    created_at: datetime


class SchedulePage(BaseModel):
    items: list[ScheduleResponse]
    page: int
    page_size: int
    total: int


class OccurrencePage(BaseModel):
    items: list[OccurrenceResponse]
    page: int
    page_size: int
    total: int
