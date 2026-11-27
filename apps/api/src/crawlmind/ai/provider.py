"""Typed boundary for local structured generation."""

from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, Field


class AIError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


class LocalModel(BaseModel):
    name: str
    digest: str | None = None
    capabilities: list[str] = Field(default_factory=list)


class AIUsage(BaseModel):
    inference_ms: int = 0
    calls: int = 0
    completed_calls: int = 0
    retries: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    model_load_ms: float | None = None
    provider_total_ms: float | None = None


@dataclass(frozen=True, slots=True)
class GenerationRequest:
    instructions: str
    data: str
    schema: dict[str, Any]
    output_tokens: int


class AIProvider(Protocol):
    @property
    def usage(self) -> AIUsage: ...

    async def inspect(self) -> LocalModel: ...

    async def generate(self, request: GenerationRequest) -> str: ...
