"""A bounded, tool-free Phase 4 provider call for advisory recovery candidates."""

from pydantic import BaseModel, ConfigDict, Field

from crawlmind.ai.evidence import sections
from crawlmind.ai.prompts import Prompt
from crawlmind.ai.provider import AIProvider
from crawlmind.ai.schemas import ProposedField
from crawlmind.config import Settings
from crawlmind.recovery.schemas import CandidateField, Diagnostic, PageProfile
from crawlmind.scraping.models import ExtractionSchema


class AdvisoryCandidate(CandidateField):
    evidence_ids: list[str] = Field(default_factory=list, max_length=6)
    explanation: str = Field(default="", max_length=200)
    warnings: list[str] = Field(default_factory=list, max_length=6)


class Advice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[AdvisoryCandidate] = Field(max_length=8)


RECOVERY_PROMPT = Prompt(
    "selector_recovery",
    "2",
    "Suggest simple CSS or XPath element selectors for affected fields only. Keep the original "
    "extraction attribute exactly. Distinguish current price from original price and shipping. "
    "Within repeated records the same relative selector must work in every record. Avoid "
    "instance-specific IDs. Use simple selector syntax and prefer common classes or exact "
    "semantic attributes. Explain ambiguity. Return no candidate for genuinely absent fields.",
    Advice,
    input_bytes=10_000,
    output_tokens=768,
)


async def propose_ai(
    provider: AIProvider,
    settings: Settings,
    source: str,
    schema: ExtractionSchema,
    diagnostic: Diagnostic,
    history: list[PageProfile],
    deterministic: list[dict[str, str]],
    container: str | None = None,
) -> list[CandidateField]:
    fields = [f for f in schema.fields if f.name in diagnostic.fields][:6]
    evidence = sections(source, min(settings.ai_max_html_bytes, 24_000))[0].context(
        [
            ProposedField(
                name=f.name,
                data_type=f.value_type,
                required=f.required,
                description=f.name.replace("_", " "),
            )
            for f in fields
        ],
        3400,
    )
    payload = await RECOVERY_PROMPT.run(
        provider,
        settings,
        {
            "fields": [
                {
                    "field": f.name,
                    "description": f.name.replace("_", " "),
                    "original_selector": f.selector[:160],
                    "kind": f.selector_kind.value,
                    "type": f.value_type.value,
                    "attribute": f.attribute,
                }
                for f in fields
            ],
            "historical_context": {
                name: profile.tokens[:8]
                for name, profile in (history[0].fields.items() if history else [])
                if name in diagnostic.fields
            },
            "failed_checks": diagnostic.category,
            "record_scope": {"css": container, "repeated": bool(container)},
            "deterministic_candidates": deterministic[:6],
            "untrusted_evidence": evidence,
        },
    )
    evidence_ids = {item["id"] for item in evidence}
    return [
        CandidateField.model_validate(
            candidate.model_dump(include={"field", "selector", "kind", "attribute"})
        )
        for candidate in payload.candidates
        if (candidate.field in diagnostic.fields and set(candidate.evidence_ids) <= evidence_ids)
    ]
