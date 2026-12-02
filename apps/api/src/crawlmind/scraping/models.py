"""Validated inputs and outputs for all scraper implementations."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


class SelectorKind(StrEnum):
    CSS = "css"
    XPATH = "xpath"
    METADATA = "metadata"


class ValueType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    URL = "url"


class RenderMode(StrEnum):
    HTTP = "http"
    BROWSER = "browser"
    AUTO = "auto"


class ExtractionField(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
    description: str | None = Field(default=None, min_length=1, max_length=250)
    selector: str = Field(min_length=1, max_length=2000)
    selector_kind: SelectorKind = SelectorKind.CSS
    value_type: ValueType = ValueType.STRING
    attribute: str | None = Field(default=None, max_length=100)
    required: bool = True
    multiple: bool = False


class ExtractionSchema(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[ExtractionField] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_names(self) -> "ExtractionSchema":
        names = [field.name for field in self.fields]
        if len(names) != len(set(names)):
            raise ValueError("extraction field names must be unique")
        return self


class ScrapeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: HttpUrl
    extraction: ExtractionSchema | None = None
    render_mode: RenderMode = RenderMode.AUTO
    timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    max_response_bytes: int = Field(default=10 * 1024 * 1024, ge=1024, le=100 * 1024 * 1024)
    max_redirects: int = Field(default=5, ge=0, le=20)
    max_retries: int = Field(default=2, ge=0, le=5)
    requests_per_second: float = Field(default=1.0, gt=0, le=100)
    respect_robots_txt: bool = True
    wait_for_selector: str | None = Field(default=None, max_length=2000)


class FieldEvidence(BaseModel):
    selector: str
    source: str
    snippet: str = Field(max_length=500)
    confidence: float = Field(ge=0, le=1)


class ScrapeResult(BaseModel):
    requested_url: str
    final_url: str
    status_code: int
    scraper: str
    data: dict[str, Any]
    evidence: dict[str, list[FieldEvidence]]
    content_hash: str
    elapsed_seconds: float = Field(ge=0)
    html: str = Field(repr=False)


class CrawlRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scrape: ScrapeRequest
    max_depth: int = Field(default=1, ge=0, le=10)
    max_pages: int = Field(default=20, ge=1, le=1000)
    concurrency: int = Field(default=1, ge=1, le=50)
    link_selector: str = Field(default="a[href]", min_length=1, max_length=2000)
    same_domain: bool = True


class CrawlResult(BaseModel):
    pages: list[ScrapeResult]
    errors: dict[str, str]
