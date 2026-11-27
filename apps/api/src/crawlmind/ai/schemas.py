"""Constrained public AI contracts and model output shapes."""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from crawlmind.jobs.schemas import FieldFormat
from crawlmind.scraping.models import ExtractionSchema, RenderMode, ValueType

FieldName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Strategy(StrEnum):
    DETERMINISTIC = "deterministic"
    AI = "ai"
    HYBRID = "hybrid"


class SchemaRequest(Contract):
    instruction: str = Field(min_length=3, max_length=2000)


class ProposedField(Contract):
    name: FieldName
    data_type: ValueType
    required: bool
    description: str = Field(min_length=1, max_length=250)
    multiple: bool = False
    format: FieldFormat | None = None


class SchemaProposal(Contract):
    fields: list[ProposedField] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_fields(self) -> "SchemaProposal":
        if len({field.name for field in self.fields}) != len(self.fields):
            raise ValueError("field names must be unique")
        for field in self.fields:
            required_types = {
                FieldFormat.MONEY: ValueType.NUMBER,
                FieldFormat.DATE: ValueType.STRING,
                FieldFormat.DATETIME: ValueType.STRING,
                FieldFormat.URL: ValueType.URL,
            }
            required_type = required_types.get(field.format) if field.format else None
            if required_type and field.data_type != required_type:
                raise ValueError("field type and format are incompatible")
        return self


class PageInput(Contract):
    url: HttpUrl
    render_mode: RenderMode = RenderMode.HTTP
    record_container: str | None = Field(default=None, max_length=160)

    @field_validator("url")
    @classmethod
    def no_destination_credentials(cls, url: HttpUrl) -> HttpUrl:
        if url.username is not None or url.password is not None:
            raise ValueError("destination URL credentials are forbidden")
        return url


class SelectorRequest(PageInput):
    schema_proposal: SchemaProposal


class ExtractionRequest(PageInput):
    strategy: Strategy = Strategy.DETERMINISTIC
    schema_proposal: SchemaProposal
    extraction_schema: ExtractionSchema | None = None
    ai_fields: list[FieldName] = Field(default_factory=list, max_length=20)
    allow_fallback: bool = False

    @model_validator(mode="after")
    def check_strategy(self) -> "ExtractionRequest":
        names = {f.name: f for f in self.schema_proposal.fields}
        if self.strategy != Strategy.AI and self.extraction_schema is None:
            raise ValueError("deterministic and hybrid extraction require selectors")
        if self.strategy != Strategy.HYBRID and (self.ai_fields or self.allow_fallback):
            raise ValueError("AI field permissions and fallback are hybrid settings")
        if self.strategy == Strategy.HYBRID and not self.ai_fields:
            raise ValueError("hybrid extraction requires explicit AI field permissions")
        if set(self.ai_fields) - names.keys() or len(set(self.ai_fields)) != len(self.ai_fields):
            raise ValueError("AI field permissions must contain unique known fields")
        if self.extraction_schema is not None:
            configured = {f.name: f for f in self.extraction_schema.fields}
            if configured.keys() != names.keys() or any(
                f.value_type != names[f.name].data_type or f.multiple != names[f.name].multiple
                for f in configured.values()
            ):
                raise ValueError("deterministic selectors must match the extraction fields")
        return self


class SelectorCandidate(Contract):
    field: FieldName
    selector: str = Field(min_length=1, max_length=160)
    kind: Literal["css", "xpath"]
    attribute: str | None = Field(default=None, max_length=60)


class SelectorSuggestions(Contract):
    candidates: list[SelectorCandidate] = Field(max_length=30)


class EvidenceValue(Contract):
    evidence_id: str = Field(pattern=r"^e[0-9]+$", max_length=10)
    snippet: str = Field(min_length=1, max_length=350)
    attribute: str | None = Field(default=None, max_length=60)
    value: str | int | float | bool = Field(union_mode="left_to_right")


class FieldCandidates(Contract):
    field: FieldName
    values: list[EvidenceValue] = Field(max_length=12)


class ExtractedCandidates(Contract):
    fields: list[FieldCandidates] = Field(max_length=20)
    missing: list[FieldName] = Field(default_factory=list, max_length=20)


class EmbeddingRequest(Contract):
    fields: list[FieldName] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def unique_fields(self) -> "EmbeddingRequest":
        if len(set(self.fields)) != len(self.fields):
            raise ValueError("embedding fields must be unique")
        return self
