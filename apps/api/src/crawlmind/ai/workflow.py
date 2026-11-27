"""Fixed LangGraph extraction workflow and read-only selector proposals."""

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any, NotRequired, TypedDict, cast

from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langsmith import tracing_context

from crawlmind.ai.evidence import Section, normalized_field, sections, validate_selector, verify
from crawlmind.ai.prompts import EXTRACTION, SELECTORS, VALIDATION
from crawlmind.ai.provider import AIError, AIProvider
from crawlmind.ai.schemas import (
    ExtractedCandidates,
    ExtractionRequest,
    ProposedField,
    SelectorCandidate,
    SelectorRequest,
    Strategy,
)
from crawlmind.config import Settings
from crawlmind.scraping.errors import ExtractionValidationError
from crawlmind.scraping.extraction import extract
from crawlmind.scraping.models import (
    ExtractionField,
    ExtractionSchema,
    FieldEvidence,
    SelectorKind,
    ValueType,
)


@dataclass(slots=True)
class ValidationMetrics:
    proposals: int = 0
    rejected: int = 0
    original_bytes: int = 0
    processed_bytes: int = 0
    sections: int = 0
    truncated: bool = False
    estimated_prompt_tokens: int = 0
    warnings: list[str] = field(default_factory=list)
    prompt_versions: dict[str, str] = field(default_factory=dict)


class ExtractionState(TypedDict):
    section: Section
    url: str
    data: NotRequired[dict[str, Any]]
    evidence: NotRequired[dict[str, list[FieldEvidence]]]
    requested: NotRequired[list[ProposedField]]
    selected: NotRequired[dict[str, Any]]
    candidates: NotRequired[ExtractedCandidates | None]
    correction: NotRequired[bool]
    degraded: NotRequired[bool]
    missing: NotRequired[list[str]]


def missing_fields(specs: list[ProposedField], data: dict[str, Any]) -> list[str]:
    return [f.name for f in specs if data.get(f.name) in (None, [], "")]


def deterministic_fields(
    html: str, extraction_schema: ExtractionSchema | None, fields: list[ProposedField], url: str
) -> tuple[dict[str, Any], dict[str, list[FieldEvidence]]]:
    data: dict[str, Any] = {}
    provenance: dict[str, list[FieldEvidence]] = {}
    if extraction_schema is None:
        return data, provenance
    specs = {f.name: f for f in fields}
    for definition in extraction_schema.fields:
        spec = specs[definition.name]
        raw_field = definition.model_copy(
            update={"value_type": ValueType.STRING, "required": False}
        )
        try:
            values, evidence = extract(html, ExtractionSchema(fields=[raw_field]), base_url=url)
            raw = values[definition.name]
            if raw not in (None, [], ""):
                data[definition.name] = (
                    [normalized_field(v, spec, url) for v in raw]
                    if definition.multiple
                    else normalized_field(raw, spec, url)
                )
                provenance.update(evidence)
        except (ExtractionValidationError, ValueError, ArithmeticError):
            continue
    return data, provenance


class ExtractionWorkflow:
    def __init__(self, settings: Settings, provider: AIProvider | None) -> None:
        self.settings = settings
        self.provider = provider
        self.calls = 0
        self.metrics = ValidationMetrics()

    def _budget(self) -> int:
        return min(
            15000,
            max(
                128,
                (self.settings.ai_max_context_tokens - self.settings.ai_max_output_tokens - 384) * 2
                - 3500,
            ),
        )

    async def extract(self, request: ExtractionRequest, html: str, url: str) -> dict[str, Any]:
        fields = request.schema_proposal.fields
        graph: StateGraph[ExtractionState, None, ExtractionState, ExtractionState] = StateGraph(
            ExtractionState
        )

        def plan(state: ExtractionState) -> dict[str, Any]:
            data, evidence = deterministic_fields(
                state["section"].html,
                request.extraction_schema if request.strategy != Strategy.AI else None,
                fields,
                url,
            )
            allowed = (
                set(request.ai_fields)
                if request.strategy == Strategy.HYBRID
                else {f.name for f in fields}
            )
            requested = [f for f in fields if f.name in allowed and f.name not in data]
            return {"data": data, "evidence": evidence, "requested": requested}

        def choose(state: ExtractionState) -> str:
            if request.strategy == Strategy.DETERMINISTIC or not state.get("requested"):
                return "finish"
            return "infer"

        async def infer(state: ExtractionState) -> dict[str, Any]:
            requested = state["requested"]
            if state.get("correction"):
                requested = [f for f in requested if f.name not in state["data"]]
            selected = state["section"].context(requested, self._budget())
            if len(selected) < len(state["section"].evidence):
                self.metrics.truncated = True
            try:
                if self.provider is None:
                    raise AIError("ai_disabled", "Local AI is disabled")
                if self.calls >= self.settings.ai_max_calls:
                    raise AIError("ai_call_limit", "AI graph reached its generation call limit")
                if not selected:
                    return {"candidates": None}
                self.calls += 1
                prompt = VALIDATION if state.get("correction") else EXTRACTION
                self.metrics.prompt_versions[prompt.name] = prompt.version
                inputs = {
                    "fields": [f.model_dump(mode="json") for f in requested],
                    "evidence": selected,
                }
                self.metrics.estimated_prompt_tokens += (len(json.dumps(inputs).encode()) + 1) // 2
                output = await prompt.run(self.provider, self.settings, inputs)
                permitted = set(f.name for f in requested)
                evidence = {
                    entry["id"]: state["section"].evidence[entry["id"]] for entry in selected
                }
                return {
                    "candidates": output,
                    "selected": {"names": permitted, "evidence": evidence},
                }
            except AIError as exc:
                required_missing = any(f.required and f.name not in state["data"] for f in fields)
                if (
                    request.strategy != Strategy.HYBRID
                    or not request.allow_fallback
                    or required_missing
                ):
                    raise
                self.metrics.warnings.append(exc.code)
                return {"candidates": None, "degraded": True}

        def ground(state: ExtractionState) -> dict[str, Any]:
            data = dict(state["data"])
            provenance = dict(state["evidence"])
            output = state.get("candidates")
            if output is None:
                return {"correction": True}
            candidate_names = [group.field for group in output.fields]
            for group in output.fields:
                self.metrics.proposals += len(group.values)
                spec = next((f for f in fields if f.name == group.field), None)
                if (
                    spec is None
                    or group.field in data
                    or group.field not in state["selected"]["names"]
                    or candidate_names.count(group.field) != 1
                ):
                    self.metrics.rejected += len(group.values)
                    continue
                valid = [
                    verify(value, spec, state["selected"]["evidence"], url)
                    for value in group.values
                ]
                matched = [item for item in valid if item is not None]
                if not matched or (
                    not spec.multiple and len({str(value) for value, _ in matched}) > 1
                ):
                    self.metrics.rejected += len(group.values)
                    continue
                self.metrics.rejected += len(valid) - len(matched)
                data[group.field] = (
                    [value for value, _ in matched] if spec.multiple else matched[0][0]
                )
                provenance[group.field] = (
                    [item for _, item in matched] if spec.multiple else [matched[0][1]]
                )
            return {
                "data": data,
                "evidence": provenance,
                "correction": bool(state.get("correction")),
            }

        def next_after_ground(state: ExtractionState) -> str:
            if (
                not state.get("correction")
                and self.calls < self.settings.ai_max_calls
                and any(f.required and f.name not in state["data"] for f in state["requested"])
            ):
                return "correct"
            return "finish"

        def correct(state: ExtractionState) -> dict[str, Any]:
            return {"correction": True}

        def finish(state: ExtractionState) -> dict[str, Any]:
            return {"missing": missing_fields(fields, state["data"])}

        graph.add_node("plan", plan)
        graph.add_node("infer", infer)
        graph.add_node("ground", ground)
        graph.add_node("correct", correct)
        graph.add_node("finish", finish)
        graph.add_edge(START, "plan")
        graph.add_conditional_edges("plan", choose, ["infer", "finish"])
        graph.add_edge("infer", "ground")
        graph.add_conditional_edges("ground", next_after_ground, ["correct", "finish"])
        graph.add_edge("correct", "infer")
        graph.add_edge("finish", END)
        compiled = graph.compile()
        with tracing_context(enabled=False):
            return await self._run_graph(compiled, request, html, url)

    async def _run_graph(
        self,
        compiled: CompiledStateGraph[ExtractionState, None, ExtractionState, ExtractionState],
        request: ExtractionRequest,
        html: str,
        url: str,
    ) -> dict[str, Any]:
        fields = request.schema_proposal.fields
        records = []
        async with asyncio.timeout(self.settings.ai_timeout_seconds):
            documents = sections(html, self.settings.ai_max_html_bytes, request.record_container)
            self.metrics.original_bytes += documents[0].original_bytes
            for section in documents:
                self.metrics.processed_bytes += section.processed_bytes
                self.metrics.truncated |= section.truncated
                self.metrics.sections += 1
                result = cast(
                    ExtractionState,
                    await compiled.ainvoke(
                        {"section": section, "url": url}, {"recursion_limit": 9}
                    ),
                )
                missing = result["missing"]
                required_missing = [f.name for f in fields if f.required and f.name in missing]
                records.append(
                    {
                        "data": {
                            f.name: result["data"].get(f.name, [] if f.multiple else None)
                            for f in fields
                        },
                        "evidence": {
                            name: [e.model_dump() for e in values]
                            for name, values in result["evidence"].items()
                        },
                        "missing": missing,
                        "required_missing": required_missing,
                        "validation_status": "invalid" if required_missing else "valid",
                        "fallback": bool(result.get("degraded")),
                    }
                )
        return {"records": records, "source_url": url, "model_calls": self.calls}

    async def selectors(self, request: SelectorRequest, html: str, url: str) -> dict[str, Any]:
        fields = request.schema_proposal.fields
        documents = sections(html, self.settings.ai_max_html_bytes, request.record_container)
        self.metrics.original_bytes = documents[0].original_bytes
        self.metrics.processed_bytes = sum(section.processed_bytes for section in documents)
        self.metrics.sections = len(documents)
        self.metrics.truncated = any(section.truncated for section in documents)
        candidates = []
        for spec in fields:
            name = spec.name.replace("_", "-")
            attribute = "href" if spec.data_type == ValueType.URL else None
            for selector, kind in (
                (f".{name}", "css"),
                (f"//*[@id='{name}']", "xpath"),
                (f"//{name}", "xpath"),
            ):
                candidates.append(
                    SelectorCandidate(
                        field=spec.name, selector=selector, kind=kind, attribute=attribute
                    )
                )
        if self.provider is not None:
            self.calls += 1
            self.metrics.prompt_versions[SELECTORS.name] = SELECTORS.version
            try:
                generated = await SELECTORS.run(
                    self.provider,
                    self.settings,
                    {
                        "fields": [f.model_dump(mode="json") for f in fields],
                        "evidence": documents[0].context(fields, self._budget()),
                    },
                )
                candidates.extend(generated.candidates)
            except AIError as exc:
                self.metrics.warnings.append(exc.code)
        proposals = []
        seen: set[tuple[str, str, str, str | None]] = set()
        for candidate in candidates:
            key = (candidate.field, candidate.selector, candidate.kind, candidate.attribute)
            matched_spec = next((f for f in fields if f.name == candidate.field), None)
            if key in seen or matched_spec is None:
                continue
            spec = matched_spec
            seen.add(key)
            try:
                validate_selector(candidate)
                definition = ExtractionField(
                    name=spec.name,
                    selector=candidate.selector,
                    selector_kind=SelectorKind(candidate.kind),
                    attribute=candidate.attribute,
                    multiple=True,
                    required=False,
                )
                hits = [
                    raw
                    for document in documents
                    for raw in extract(
                        document.html, ExtractionSchema(fields=[definition]), base_url=url
                    )[0][spec.name]
                ]
                if not hits or len(hits) > 250:
                    continue
                values = [normalized_field(hit, spec, url) for hit in hits]
            except (AIError, ExtractionValidationError, ValueError, ArithmeticError):
                continue
            evidence = [
                entry.id
                for document in documents
                for entry in document.evidence.values()
                if (
                    entry.attributes.get(candidate.attribute) if candidate.attribute else entry.text
                )
                in hits
            ][:5]
            ambiguous = not spec.multiple and len(hits) != len(documents)
            proposals.append(
                {
                    **candidate.model_dump(),
                    "matched_count": len(hits),
                    "samples": values[:5],
                    "type_valid": True,
                    "evidence_ids": evidence,
                    "score": 0.5 if ambiguous else 1.0,
                    "warnings": ["ambiguous_match_count"] if ambiguous else [],
                }
            )
        return {
            "candidates": sorted(proposals, key=lambda item: -item["score"])[:30],
            "record_container": request.record_container,
            "model_calls": self.calls,
        }
