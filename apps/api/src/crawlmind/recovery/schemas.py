"""Recovery policy and persisted evidence contracts."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from crawlmind.scraping.models import SelectorKind


class PolicyMode(StrEnum):
    DISABLED = "disabled"
    SUGGEST_ONLY = "suggest_only"
    AUTO_RECOVER = "auto_recover"


class RecoveryPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: PolicyMode = PolicyMode.DISABLED
    allow_ai: bool = False
    auto_rollback: bool = True
    minimum_score: float = Field(default=0.85, ge=0.60, le=1)
    minimum_samples: int = Field(default=2, ge=2, le=24)
    maximum_attempts: int = Field(default=3, ge=1, le=5)
    maximum_changed_fields: int = Field(default=3, ge=1, le=6)
    cooldown_seconds: int = Field(default=300, ge=0, le=86400)


class CandidateField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    selector: str = Field(min_length=1, max_length=160)
    kind: Literal[SelectorKind.CSS, SelectorKind.XPATH, SelectorKind.METADATA]
    attribute: str | None = Field(default=None, max_length=64)


class SelectorPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[CandidateField] = Field(default_factory=list, max_length=6)
    container: str | None = Field(default=None, max_length=160)


class FieldProfile(BaseModel):
    selector: str
    kind: SelectorKind
    value_type: str
    required: bool
    multiple: bool
    format_pattern: str | None = None
    tokens: list[str] = Field(max_length=24)
    stable_attributes: dict[str, str]
    tag: str
    path: list[str] = Field(max_length=6)
    cardinality: int
    completeness: float
    fingerprint: str


class PageProfile(BaseModel):
    structure: str
    content: str
    fields: dict[str, FieldProfile]
    record_count: int
    container_tokens: list[str] = Field(default_factory=list, max_length=24)
    container_tag: str | None = None


class Diagnostic(BaseModel):
    category: str
    eligible: bool = False
    fields: list[str] = Field(default_factory=list)
    original_selectors: dict[str, str] = Field(default_factory=dict)
    historical_samples: int = 0
    match_counts: dict[str, int] = Field(default_factory=dict)
    field_issues: dict[str, str] = Field(default_factory=dict)
    structure_changed: bool = False
    container_missing: bool = False
