"""Generate bounded selector plans and verify them against contextual DOM evidence."""

from collections.abc import Iterable
from dataclasses import dataclass

from bs4 import Tag

from crawlmind.jobs.schemas import JobExecutionConfiguration
from crawlmind.records.normalization import record_identity
from crawlmind.recovery.dom import (
    Document,
    ExtractedPage,
    InspectionError,
    Scope,
    candidate_safe,
    field_context,
    inspect_page,
    node_tokens,
    stable_attributes,
)
from crawlmind.recovery.schemas import (
    CandidateField,
    Diagnostic,
    FieldProfile,
    PageProfile,
    SelectorPlan,
)
from crawlmind.scraping.models import ExtractionField, ExtractionSchema, SelectorKind

MAX_CANDIDATES = 12
MAX_FIELD_SELECTORS = 24
MAX_CONTAINERS = 10


@dataclass(frozen=True)
class ValidatedPlan:
    plan: SelectorPlan
    schema: ExtractionSchema
    score: float
    counts: dict[str, int]
    components: dict[str, float]
    signature: tuple[str, ...]
    independent_samples: int
    records: int


def apply_plan(schema: ExtractionSchema, plan: SelectorPlan) -> ExtractionSchema:
    changes = {value.field: value for value in plan.fields}
    if len(changes) != len(plan.fields) or set(changes) - {field.name for field in schema.fields}:
        raise InspectionError("invalid_plan_fields")
    fields = []
    for field in schema.fields:
        change = changes.get(field.name)
        if change is not None:
            if not candidate_safe(change) or change.attribute != field.attribute:
                raise InspectionError("unsafe_selector")
            field = field.model_copy(
                update={"selector": change.selector, "selector_kind": change.kind}
            )
        fields.append(field)
    return ExtractionSchema(fields=fields)


def _field_profiles(
    profiles: Iterable[PageProfile], fields: Iterable[ExtractionField]
) -> dict[str, FieldProfile]:
    history = list(profiles)
    return {
        field.name: next(
            profile.fields[field.name] for profile in history if field.name in profile.fields
        )
        for field in fields
        if any(field.name in profile.fields for profile in history)
    }


def _selectors(node: Tag, *, xpath: bool = True) -> Iterable[tuple[str, SelectorKind]]:
    attrs = stable_attributes(node)
    if "id" in attrs and " " not in attrs["id"]:
        yield f"#{attrs['id']}", SelectorKind.CSS
    for name, value in attrs.items():
        if name not in {"class", "id"}:
            yield f'[{name}="{value}"]', SelectorKind.CSS
            if xpath:
                yield f"//{node.name}[@{name}='{value}']", SelectorKind.XPATH
    for value in attrs.get("class", "").split():
        yield f".{value}", SelectorKind.CSS
    parent = node.parent
    if isinstance(parent, Tag) and parent.name not in {"html", "body"}:
        for value in stable_attributes(parent).get("class", "").split()[:1]:
            yield f".{value} > {node.name}", SelectorKind.CSS
    if node.name == "meta":
        key = node.get("name") or node.get("property")
        if isinstance(key, str):
            yield key.removeprefix("og:"), SelectorKind.METADATA
    if node.name == "title":
        yield "title", SelectorKind.METADATA
    yield node.name, SelectorKind.CSS


def _replacements(
    scopes: list[Scope],
    field: ExtractionField,
    profile: FieldProfile | None,
) -> Iterable[CandidateField]:
    if not scopes:
        return
    ranked = sorted(
        (
            (field_context(field, tag, profile), index, tag)
            for index, tag in enumerate(scopes[0].root.find_all(True))
        ),
        key=lambda entry: (-entry[0], entry[1]),
    )
    for strength, _, tag in ranked[:MAX_FIELD_SELECTORS]:
        if not strength:
            break
        for selector, kind in _selectors(tag):
            if selector == field.selector and kind == field.selector_kind:
                continue
            yield CandidateField(
                field=field.name, selector=selector, kind=kind, attribute=field.attribute
            )


def _containers(document: Document, current: str | None) -> Iterable[str | None]:
    yield current
    if current is None:
        return
    for tag in document.root.find_all(["article", "section", "li", "div", "tr"], limit=200):
        if not node_tokens(tag) & {
            "product",
            "item",
            "card",
            "record",
            "listing",
            "book",
            "article",
        }:
            continue
        for selector, _ in _selectors(tag, xpath=False):
            if selector != current and selector != tag.name:
                yield selector


def _validate(
    plan: SelectorPlan,
    schema: ExtractionSchema,
    config: JobExecutionConfiguration,
    documents: list[Document],
    profiles: list[PageProfile],
) -> ValidatedPlan:
    if not documents:
        raise InspectionError("no_validation_samples")
    proposed = apply_plan(schema, plan)
    previous = _field_profiles(profiles, schema.fields)
    changed = {field.field for field in plan.fields}
    counts: dict[str, int] = {}
    signatures: list[str] = []
    evidence = strong = records = stable = structure = 0
    anchors = changed | (
        {f.name for f in schema.fields if f.required}
        if plan.container != config.record_container
        else set()
    )
    for document in documents:
        scopes = document.scopes(plan.container)
        if not scopes or (len(scopes) > 1 and not config.identity_fields):
            raise InspectionError("record_scope_invalid")
        if plan.container != config.record_container and (
            not profiles or len(scopes) < 2 or max(p.record_count for p in profiles) < 2
        ):
            raise InspectionError("container_samples_insufficient")
        page = inspect_page(document, proposed, config.field_formats, plan.container)
        if page.issues:
            raise InspectionError("incomplete_candidate")
        identities: set[str] = set()
        for index, (scope, row) in enumerate(zip(scopes, page.records, strict=True)):
            key = record_identity(row, config.identity_fields, document.url)
            if key in identities:
                raise InspectionError("duplicate_record_identity")
            identities.add(key)
            leaf_roles: dict[str, str] = {}
            for field in proposed.fields:
                result = scope.read(field, config.field_formats.get(field.name))
                for node in result.nodes:
                    identifier = str(node.get("data-crawlmind-recovery-id"))
                    if identifier in leaf_roles and (
                        field.name in anchors or leaf_roles[identifier] in anchors
                    ):
                        raise InspectionError("cross_field_identity")
                    leaf_roles[identifier] = field.name
                    if field.name not in anchors:
                        continue
                    history = previous.get(field.name)
                    strength = field_context(field, node, history)
                    if strength < 2:
                        raise InspectionError("field_identity_unproven")
                    evidence += 1
                    strong += int(strength == 3)
                    stable += int(bool(stable_attributes(node)))
                    structure += int(
                        history is not None
                        and bool(
                            set(history.tokens) & node_tokens(node) or history.tag == node.name
                        )
                    )
                    signatures.append(f"{document.url}:{index}:{field.name}:{identifier}")
                    counts[field.name] = counts.get(field.name, 0) + 1
                if field.name in anchors and not result.values:
                    raise InspectionError("field_identity_unproven")
            records += 1
    if not evidence or not records:
        raise InspectionError("no_field_evidence")
    components = {
        "required_completeness": 1.0,
        "type_and_cardinality": 1.0,
        "semantic_alignment": 0.75 + 0.25 * strong / evidence,
        "historical_structure": structure / evidence,
        "stable_attributes": stable / evidence,
        "independent_agreement": min(1.0, len({d.url for d in documents}) / 2),
    }
    weights = (0.2, 0.15, 0.30, 0.10, 0.10, 0.15)
    return ValidatedPlan(
        plan,
        proposed,
        round(sum(a * b for a, b in zip(components.values(), weights, strict=True)), 4),
        counts,
        components,
        tuple(signatures),
        len({d.url for d in documents}),
        records,
    )


def validate_plan(
    plan: SelectorPlan,
    schema: ExtractionSchema,
    config: JobExecutionConfiguration,
    documents: list[Document],
    profiles: list[PageProfile],
) -> ValidatedPlan:
    return _validate(plan, schema, config, documents, profiles)


def eligible_changes(
    document: Document,
    result: ExtractedPage,
    schema: ExtractionSchema,
    config: JobExecutionConfiguration,
    history: list[PageProfile],
) -> Diagnostic:
    affected = [name for name in result.issues if name != "__container__"]
    container_missing = "__container__" in result.issues
    diagnostic = Diagnostic(
        category="healthy" if not result.issues else "missing_or_unproven",
        fields=affected,
        historical_samples=len(history),
        match_counts=result.match_counts,
        field_issues=result.issues,
        container_missing=container_missing,
        original_selectors={f.name: f.selector for f in schema.fields if f.name in affected},
    )
    if not result.issues:
        return diagnostic
    if "invalid_selector" in result.issues.values():
        return diagnostic.model_copy(update={"category": "invalid_configuration"})
    if not history:
        return diagnostic.model_copy(update={"category": "insufficient_history"})
    if container_missing:
        trial = rank_candidates(schema, config, [document], history, diagnostic, 6)
        if trial.candidates:
            return diagnostic.model_copy(
                update={
                    "category": "container_changed",
                    "eligible": True,
                    "structure_changed": True,
                }
            )
        return diagnostic
    profiles = _field_profiles(history, schema.fields)
    scopes = document.scopes(config.record_container)
    for field in schema.fields:
        if field.name not in affected:
            continue
        for index, change in enumerate(_replacements(scopes, field, profiles.get(field.name))):
            if index >= MAX_FIELD_SELECTORS:
                break
            if not candidate_safe(change):
                continue
            candidate = field.model_copy(
                update={"selector": change.selector, "selector_kind": change.kind}
            )
            if any(
                (read := scope.read(candidate, config.field_formats.get(field.name))).values
                and not read.error
                and all(
                    field_context(field, node, profiles.get(field.name)) >= 2 for node in read.nodes
                )
                for scope in scopes
            ):
                return diagnostic.model_copy(
                    update={
                        "category": "structural_extraction_failure",
                        "eligible": True,
                        "structure_changed": True,
                    }
                )
    return diagnostic


@dataclass(frozen=True)
class Ranking:
    candidates: list[ValidatedPlan]
    rejected: int
    ambiguous: bool


def rank_candidates(
    schema: ExtractionSchema,
    config: JobExecutionConfiguration,
    documents: list[Document],
    history: list[PageProfile],
    diagnostic: Diagnostic,
    max_changed: int,
    extras: list[CandidateField] | None = None,
    *,
    only_extra: bool = False,
) -> Ranking:
    if not documents or len(diagnostic.fields) > max_changed:
        return Ranking([], 0, False)
    candidates: dict[tuple[str, ...], ValidatedPlan] = {}
    previous = _field_profiles(history, schema.fields)
    containers: set[str | None] = set()
    rejected = 0
    for container in _containers(documents[0], config.record_container):
        if container in containers:
            continue
        if len(containers) >= MAX_CONTAINERS:
            break
        containers.add(container)
        if not diagnostic.container_missing and container != config.record_container:
            break
        try:
            scopes = [scope for document in documents for scope in document.scopes(container)]
        except InspectionError:
            rejected += 1
            continue
        if not scopes:
            continue
        plans: list[list[CandidateField]] = [[]]
        for field in schema.fields:
            if field.name not in diagnostic.fields and not diagnostic.container_missing:
                continue
            original = all(
                (read := scope.read(field, config.field_formats.get(field.name))).values
                and not read.error
                for scope in scopes
            )
            if original and field.name not in diagnostic.fields:
                continue
            options: list[CandidateField] = []
            seen: set[tuple[str, ...]] = set()
            choices = list(extras or [])
            if not only_extra:
                choices.extend(_replacements(scopes, field, previous.get(field.name)))
            for change in choices[: MAX_FIELD_SELECTORS + len(extras or [])]:
                if change.field != field.name or change.attribute != field.attribute:
                    continue
                if not candidate_safe(change):
                    rejected += 1
                    continue
                candidate = field.model_copy(
                    update={"selector": change.selector, "selector_kind": change.kind}
                )
                reads = [s.read(candidate, config.field_formats.get(field.name)) for s in scopes]
                if not all(
                    read.values
                    and not read.error
                    and all(
                        field_context(field, node, previous.get(field.name)) >= 2
                        for node in read.nodes
                    )
                    for read in reads
                ):
                    rejected += 1
                    continue
                signature = tuple(
                    str(node.get("data-crawlmind-recovery-id"))
                    for read in reads
                    for node in read.nodes
                )
                if signature not in seen:
                    seen.add(signature)
                    options.append(change)
                if len(options) >= 3:
                    break
            if not options and field.required:
                plans = []
                break
            if options:
                plans = [[*plan, choice] for plan in plans for choice in options][:MAX_CANDIDATES]
        for changes in plans:
            if len(changes) > max_changed or (not changes and container == config.record_container):
                continue
            try:
                accepted = validate_plan(
                    SelectorPlan(fields=changes, container=container),
                    schema,
                    config,
                    documents,
                    history,
                )
            except (InspectionError, ValueError):
                rejected += 1
            else:
                candidates.setdefault(accepted.signature, accepted)
    ranked = sorted(candidates.values(), key=lambda candidate: -candidate.score)[:MAX_CANDIDATES]
    ambiguous = len(ranked) > 1 and ranked[0].score - ranked[1].score < 0.10
    return Ranking(ranked, rejected, ambiguous)
