"""Typed graph, operation, output, and monitoring contracts."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator

from crawlmind.scheduling.schemas import SchedulePreview

Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")]
FieldName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Number = Annotated[float, Field(allow_inf_nan=False, ge=-1e100, le=1e100)]
ValueType = Literal["string", "number", "integer", "boolean", "date", "url"]
Comparison = Literal["eq", "ne", "gt", "gte", "lt", "lte", "contains", "is_null", "is_not_null"]
RuleType = Literal[
    "any",
    "string",
    "absolute_increase",
    "absolute_decrease",
    "percentage_increase",
    "percentage_decrease",
    "available",
    "unavailable",
    "added",
    "removed",
]
ChannelType = Literal["in_app", "webhook", "discord", "telegram", "smtp"]
NodeType = Literal[
    "manual_trigger",
    "schedule_trigger",
    "scrape_job",
    "filter",
    "transform",
    "validate",
    "deduplicate",
    "aggregate",
    "condition",
    "change_detection",
    "notification",
    "csv",
    "json",
]
DataKind = Literal["trigger", "records", "changes", "receipt", "artifact"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ManualConfig(Contract):
    pass


class ScheduleConfig(SchedulePreview):
    misfire_policy: Literal["skip", "coalesce"] = "coalesce"
    overlap_policy: Literal["skip"] = "skip"
    enabled: bool = True
    misfire_grace_seconds: int = Field(default=300, ge=0, le=86400)


class ScrapeConfig(Contract):
    job_id: UUID
    version: int | None = Field(default=None, ge=1, le=1_000_000_000)
    allow_partial: bool = False


class Predicate(Contract):
    field: FieldName
    operator: Comparison
    value: str | Number | bool | None = None

    @model_validator(mode="after")
    def validate_operand(self) -> "Predicate":
        if self.operator in {"gt", "gte", "lt", "lte"} and (
            self.value is None or isinstance(self.value, bool)
        ):
            raise ValueError("ordered comparisons require a numeric or string operand")
        if self.operator == "contains" and not isinstance(self.value, str):
            raise ValueError("contains requires a string operand")
        return self


class FilterConfig(Contract):
    predicate: Predicate


class Calculation(Contract):
    field: FieldName
    output: FieldName
    operator: Literal["add", "subtract", "multiply", "divide"]
    value: Number

    @model_validator(mode="after")
    def validate_division(self) -> "Calculation":
        if self.operator == "divide" and self.value == 0:
            raise ValueError("division requires a nonzero operand")
        return self


class TransformConfig(Contract):
    select: list[FieldName] = Field(default_factory=list, max_length=100)
    remove: list[FieldName] = Field(default_factory=list, max_length=100)
    rename: dict[FieldName, FieldName] = Field(default_factory=dict, max_length=100)
    trim: list[FieldName] = Field(default_factory=list, max_length=100)
    lowercase: list[FieldName] = Field(default_factory=list, max_length=100)
    convert: dict[FieldName, ValueType] = Field(default_factory=dict, max_length=100)
    date_formats: dict[FieldName, Literal["iso", "year_month", "year"]] = Field(
        default_factory=dict, max_length=100
    )
    calculations: list[Calculation] = Field(default_factory=list, max_length=30)


class FieldCheck(Contract):
    field: FieldName
    required: bool = True
    value_type: ValueType | None = None
    minimum: Number | None = None
    maximum: Number | None = None
    allowed: list[str | Number | bool] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_range(self) -> "FieldCheck":
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError("minimum cannot exceed maximum")
        return self


class ValidateConfig(Contract):
    checks: list[FieldCheck] = Field(default_factory=list, max_length=100)
    require_evidence: bool = False
    on_invalid: Literal["fail", "drop"] = "fail"


class DedupConfig(Contract):
    identity_fields: list[FieldName] = Field(default_factory=list, max_length=20)


class AggregateConfig(Contract):
    operation: Literal["count", "sum", "average", "min", "max"] = "count"
    field: FieldName | None = None
    group_by: list[FieldName] = Field(default_factory=list, max_length=10)
    output: FieldName = "result"

    @model_validator(mode="after")
    def validate_field(self) -> "AggregateConfig":
        if self.operation != "count" and not self.field:
            raise ValueError("numeric aggregation requires a field")
        if self.output in self.group_by:
            raise ValueError("output cannot replace a grouping field")
        return self


class ConditionConfig(Contract):
    subject: Literal["count", "any_field"] = "count"
    predicate: Predicate


class Rule(Contract):
    field: FieldName | None = None
    comparison: RuleType = "any"
    threshold: Number = Field(default=0, ge=0)
    currency_field: FieldName | None = None
    unit_field: FieldName | None = None

    @model_validator(mode="after")
    def validate_field(self) -> "Rule":
        if not self.field and self.comparison not in {"any", "added", "removed"}:
            raise ValueError("field-specific change rules require a field")
        return self


class ChangeConfig(Contract):
    fields: list[FieldName] = Field(default_factory=list, max_length=50)
    complete_single_page_scope: bool = False


class NotifyConfig(Contract):
    channel_id: UUID | None = None
    template: str = Field(
        default="Workflow {{workflow.name}} completed a step.", min_length=1, max_length=1500
    )


class ExportConfig(Contract):
    fields: list[FieldName] = Field(default_factory=list, max_length=100)


class NodeConfig(Contract):
    id: Identifier
    type: NodeType
    name: Name
    config: dict[str, JsonValue] = Field(default_factory=dict, max_length=32)
    attempts: int = Field(default=2, ge=1, le=5)
    timeout_seconds: int | None = Field(default=None, ge=5, le=3600)


class Edge(Contract):
    id: Identifier
    source: Identifier
    target: Identifier
    branch: Literal["true", "false"] | None = None


class Graph(Contract):
    nodes: list[NodeConfig] = Field(min_length=1, max_length=100)
    edges: list[Edge] = Field(default_factory=list, max_length=300)


class Position(Contract):
    x: Annotated[float, Field(ge=-20000, le=20000, allow_inf_nan=False)]
    y: Annotated[float, Field(ge=-20000, le=20000, allow_inf_nan=False)]


class GraphPublication(Contract):
    name: Name
    description: str = Field(default="", max_length=2000)
    graph: Graph
    layout: dict[Identifier, Position] = Field(default_factory=dict, max_length=100)
    enabled: bool = True


class GraphUpdate(GraphPublication):
    expected_revision: int = Field(ge=1)


class Restore(Contract):
    expected_revision: int = Field(ge=1)


class WorkflowData(Contract):
    kind: DataKind
    source_run_id: UUID | None = None
    job_id: UUID | None = None
    rows: list[dict[str, JsonValue]] = Field(default_factory=list, max_length=10000)
    grounded: list[bool] = Field(default_factory=list, max_length=10000)
    branch: Literal["true", "false"] | None = None
    amount: int = Field(default=0, ge=0)
    artifact_id: UUID | None = None
    observation_reference: bool = False


class RuleCreate(Rule):
    job_id: UUID
    enabled: bool = True


class RuleUpdate(Rule):
    enabled: bool = True


class ChannelInput(Contract):
    name: Name
    channel_type: ChannelType
    configuration: dict[str, JsonValue] | None = Field(default=None, max_length=12)
    enabled: bool = True


class TemplateInput(Contract):
    job_id: UUID
    channel_id: UUID | None = None
    name: Name | None = None


class EventFilters(Contract):
    job_id: UUID | None = None
    field: FieldName | None = None
    change_type: Literal["added", "removed", "modified"] | None = None
    after: date | None = None
    before: date | None = None
