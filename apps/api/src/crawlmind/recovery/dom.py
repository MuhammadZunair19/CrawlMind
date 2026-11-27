"""Bounded contextual DOM evidence for deterministic recovery."""

import re
from dataclasses import dataclass
from typing import Any

from bs4 import BeautifulSoup, Comment, Tag
from lxml import etree, html

from crawlmind.ai.evidence import normalized_field, validate_selector
from crawlmind.ai.provider import AIError
from crawlmind.ai.schemas import ProposedField, SelectorCandidate
from crawlmind.jobs.schemas import FieldFormat
from crawlmind.records.normalization import content_fingerprint
from crawlmind.recovery.schemas import CandidateField, FieldProfile, PageProfile
from crawlmind.scraping.errors import ExtractionValidationError
from crawlmind.scraping.extraction import xpath_matches
from crawlmind.scraping.models import ExtractionField, ExtractionSchema, FieldEvidence, SelectorKind

MAX_NODES = 1600
MAX_RECORDS = 24
MAX_DOCUMENT_BYTES = 200_000
_MARKER = "data-crawlmind-recovery-id"
_STABLE = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,45}\Z")
_ALIASES = {
    "name": "title",
    "cost": "price",
    "amount": "price",
    "stock": "availability",
    "stars": "rating",
    "score": "rating",
    "link": "url",
    "href": "url",
    "previous": "original",
    "regular": "original",
    "was": "original",
    "old": "original",
    "msrp": "original",
    "former": "original",
    "reviews": "review",
    "ad": "advertisement",
    "ads": "advertisement",
    "sponsored": "advertisement",
    "delivery": "shipping",
    "discounted": "current",
    "sale": "current",
    "now": "current",
}
_QUALIFIERS = frozenset({"original", "shipping", "advertisement", "category", "review", "count"})
_PAGE_BARRIER = re.compile(
    r"^(?:access denied|forbidden|sign in|log in|login required|verify (?:that )?you are human|"
    r"just a moment|attention required|captcha|too many requests)\b",
    re.I,
)
_VISIBLE_TAG_DENY = {"script", "style", "template", "noscript", "iframe", "object", "svg"}


class InspectionError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z]{2,24}", text.lower()[:400])
    return {_ALIASES.get(word, word) for word in words}


def stable_attributes(tag: Tag) -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in tag.attrs.items():
        if key not in {
            "id",
            "class",
            "aria-label",
            "itemprop",
            "role",
            "name",
            "property",
        } and not (key.startswith("data-") and key != _MARKER and _STABLE.fullmatch(key)):
            continue
        if isinstance(value, str):
            text = value
        elif isinstance(value, list):
            text = " ".join(value[:6])
        else:
            continue
        # Dynamic identifiers, stock values, URLs and free-form text do not enter profiles.
        words = text.split()
        if (
            len(text) <= 64
            and 1 <= len(words) <= 6
            and all(_STABLE.fullmatch(word) and not re.search(r"[0-9]{2,}", word) for word in words)
        ):
            result[key] = " ".join(words)
        if len(result) >= 8:
            break
    return result


def node_tokens(tag: Tag) -> set[str]:
    own = tokens(" ".join(stable_attributes(tag).values()))
    if tag.name in {"del", "s", "strike"}:
        own.add("original")
    # A short label immediately before a value is identity evidence. Never use the value text.
    sibling = tag.previous_sibling
    if isinstance(sibling, Tag) and sibling.name in {"label", "dt", "legend"}:
        own |= tokens(sibling.get_text(" ", strip=True)[:80])
    parent = tag.parent
    if isinstance(parent, Tag) and parent.name not in {"html", "body"}:
        own |= tokens(" ".join(stable_attributes(parent).values()))
        label = parent.find(["label", "dt"], recursive=False)
        if isinstance(label, Tag):
            own |= tokens(label.get_text(" ", strip=True)[:80])
    if tag.find_parent(["aside", "nav"]) is not None:
        own.add("advertisement")
    return own


def field_context(field: ExtractionField, node: Tag, history: FieldProfile | None) -> int:
    expected = tokens(field.name)
    observed = node_tokens(node)
    historical = set(history.tokens) if history else set()
    if (observed & _QUALIFIERS) - expected:
        return 0
    role_words = {"title", "price", "availability", "rating", "url", "sku", "description", "date"}
    expected_roles = expected & role_words
    if expected_roles and observed & role_words and not expected_roles & observed:
        return 0
    qualifiers = expected & _QUALIFIERS
    if qualifiers - observed:
        return 0
    if "current" in expected and "original" in observed:
        return 0
    if expected & observed - {"product", "item", "record", "value"}:
        return 3 if (expected_roles & observed or qualifiers) else 2
    if history is not None and historical & observed - {"product", "item", "record", "value"}:
        exact = any(
            stable_attributes(node).get(k) == v for k, v in history.stable_attributes.items()
        )
        return 3 if exact else 2
    return 0


def _validate_candidate(candidate: CandidateField) -> None:
    if candidate.kind == SelectorKind.METADATA:
        if not _STABLE.fullmatch(candidate.selector) or candidate.attribute is not None:
            raise InspectionError("unsafe_selector")
        return
    try:
        validate_selector(
            SelectorCandidate(
                field=candidate.field,
                selector=candidate.selector,
                kind=candidate.kind.value,
            )
        )
    except (AIError, ValueError) as exc:
        raise InspectionError("unsafe_selector") from exc


def candidate_safe(candidate: CandidateField) -> bool:
    try:
        _validate_candidate(candidate)
    except InspectionError:
        return False
    return True


@dataclass(frozen=True)
class Read:
    values: list[Any]
    nodes: list[Tag]
    error: str | None = None


class Scope:
    def __init__(self, root: Tag, url: str) -> None:
        self.root = root
        self.url = url
        self._xpath: etree._Element | None = None
        self._ids = {str(tag[_MARKER]): tag for tag in root.find_all(True) if tag.has_attr(_MARKER)}
        if root.has_attr(_MARKER):
            self._ids[str(root[_MARKER])] = root

    def nodes(self, field: ExtractionField) -> list[Tag]:
        if field.selector_kind == SelectorKind.CSS:
            return self.root.select(field.selector, limit=MAX_RECORDS + 1)
        if field.selector_kind == SelectorKind.METADATA:
            if field.selector == "title":
                node = self.root.find("title")
                return [node] if isinstance(node, Tag) else []
            return [
                tag
                for tag in self.root.find_all("meta")
                if (
                    tag.get("name") == field.selector
                    or tag.get("property") in {field.selector, f"og:{field.selector}"}
                )
            ][: MAX_RECORDS + 1]
        if self._xpath is None:
            self._xpath = html.fromstring(str(self.root))
        matches = xpath_matches(self._xpath, field.selector, field.name)
        return [
            self._ids[key]
            for match in matches[: MAX_RECORDS + 1]
            if isinstance(match, etree._Element) and (key := match.get(_MARKER)) in self._ids
        ]

    def read(self, field: ExtractionField, field_format: FieldFormat | None) -> Read:
        try:
            nodes = self.nodes(field)
        except (
            ExtractionValidationError,
            SyntaxError,
            ValueError,
            NotImplementedError,
            etree.ParserError,
        ):
            return Read([], [], "invalid_selector")
        if not nodes:
            return Read([], [], "required_missing" if field.required else None)
        if len(nodes) > (MAX_RECORDS if field.multiple else 1):
            return Read([], nodes, "unexpected_cardinality")
        spec = ProposedField(
            name=field.name,
            data_type=field.value_type,
            required=field.required,
            description=field.name,
            multiple=field.multiple,
            format=field_format,
        )
        values = []
        try:
            for node in nodes:
                attribute = "content" if node.name == "meta" else field.attribute
                raw = node.get(attribute) if attribute else node.get_text(" ", strip=True)
                if isinstance(raw, list):
                    raw = " ".join(raw)
                if not isinstance(raw, str) or not raw.strip() or len(raw) > 4096:
                    return Read([], nodes, "missing_value")
                values.append(normalized_field(raw, spec, self.url))
        except (ArithmeticError, ValueError, ExtractionValidationError):
            return Read([], nodes, "invalid_type")
        return Read(values, nodes)


class Document:
    def __init__(self, source: str, url: str, status_code: int = 200) -> None:
        if status_code in {401, 403, 407, 429}:
            raise InspectionError("access_restriction")
        if not 200 <= status_code < 300:
            raise InspectionError("http_error")
        if len(source.encode()) > MAX_DOCUMENT_BYTES:
            raise InspectionError("dom_limit")
        soup = BeautifulSoup(source, "lxml")
        if any(
            _PAGE_BARRIER.match(t.get_text(" ", strip=True)[:100])
            for t in soup.find_all(["title", "h1"], limit=8)
        ) or soup.select_one(
            'input[type="password"], form#challenge-form, .g-recaptcha, .h-captcha'
        ):
            raise InspectionError("access_restriction")
        elements = soup.find_all(True, limit=MAX_NODES + 1)
        if len(elements) > MAX_NODES:
            raise InspectionError("dom_limit")
        for comment in soup.find_all(string=lambda value: isinstance(value, Comment)):
            comment.extract()
        for index, node in enumerate(elements):
            if node.decomposed:
                continue
            style = str(node.get("style", "")).lower().replace(" ", "")
            if (
                node.name in _VISIBLE_TAG_DENY
                or node.has_attr("hidden")
                or node.get("aria-hidden") == "true"
                or "display:none" in style
                or "visibility:hidden" in style
            ):
                node.decompose()
                continue
            node[_MARKER] = str(index)
        self.root = soup
        self.url = url

    def scopes(self, container: str | None) -> list[Scope]:
        if not container:
            return [Scope(self.root, self.url)]
        _validate_candidate(
            CandidateField(field="record", selector=container, kind=SelectorKind.CSS)
        )
        try:
            roots = self.root.select(container, limit=MAX_RECORDS + 1)
        except (SyntaxError, ValueError, NotImplementedError) as exc:
            raise InspectionError("unsafe_selector") from exc
        if len(roots) > MAX_RECORDS:
            raise InspectionError("record_limit")
        ids = {id(root) for root in roots}
        if any(id(parent) in ids for root in roots for parent in root.parents):
            raise InspectionError("overlapping_records")
        return [Scope(root, self.url) for root in roots]


@dataclass(frozen=True)
class ExtractedPage:
    records: list[dict[str, Any]]
    evidence: list[dict[str, list[FieldEvidence]]]
    profile: PageProfile | None
    issues: dict[str, str]
    match_counts: dict[str, int]


def inspect_page(
    document: Document,
    schema: ExtractionSchema,
    formats: dict[str, FieldFormat],
    container: str | None,
    history: PageProfile | None = None,
) -> ExtractedPage:
    scopes = document.scopes(container)
    rows: list[dict[str, Any]] = []
    evidence: list[dict[str, list[FieldEvidence]]] = []
    issues: dict[str, str] = {}
    reads: dict[str, list[Read]] = {field.name: [] for field in schema.fields}
    for scope in scopes:
        data: dict[str, Any] = {}
        provenance: dict[str, list[FieldEvidence]] = {}
        for field in schema.fields:
            result = scope.read(field, formats.get(field.name))
            reads[field.name].append(result)
            previous = history.fields.get(field.name) if history else None
            if result.error:
                issues[field.name] = result.error
            elif (
                previous is not None
                and previous.tokens
                and result.nodes
                and any(
                    (node_tokens(node) & _QUALIFIERS) - tokens(field.name) for node in result.nodes
                )
            ):
                # Unlabelled legacy selectors remain valid unless context contradicts their role.
                issues[field.name] = "inconsistent_semantics"
            data[field.name] = (
                result.values if field.multiple else (result.values[0] if result.values else None)
            )
            provenance[field.name] = [
                FieldEvidence(
                    selector=field.selector,
                    source=field.selector_kind.value,
                    snippet=f"<{node.name}>",
                    confidence=1.0,
                )
                for node in result.nodes
                if result.values
            ]
        rows.append(data)
        evidence.append(provenance)
    counts = {name: sum(len(read.nodes) for read in samples) for name, samples in reads.items()}
    if not scopes:
        return ExtractedPage([], [], None, {"__container__": "container_missing"}, counts)
    profiles = {}
    for field in schema.fields:
        samples = reads[field.name]
        matches = [node for read in samples if not read.error for node in read.nodes]
        if not matches:
            continue
        node = matches[0]
        common = set.intersection(*(node_tokens(n) for n in matches))
        attributes = stable_attributes(node)
        attrs = {
            k: v
            for k, v in attributes.items()
            if all(stable_attributes(n).get(k) == v for n in matches)
        }
        path = [n.name for n in [node, *list(node.parents)[:5]] if isinstance(n, Tag)]
        signature = {"path": path, "attrs": attrs, "tokens": sorted(common)[:24]}
        profiles[field.name] = FieldProfile(
            selector=field.selector,
            kind=field.selector_kind,
            value_type=field.value_type.value,
            required=field.required,
            multiple=field.multiple,
            format_pattern=formats[field.name].value if field.name in formats else None,
            cardinality=max(len(read.values) for read in samples),
            completeness=sum(bool(read.values) for read in samples) / len(samples),
            tag=node.name,
            path=path,
            stable_attributes=attrs,
            tokens=signature["tokens"],
            fingerprint=content_fingerprint(signature),
        )
    profile = PageProfile(
        structure=content_fingerprint(
            {name: profile.fingerprint for name, profile in profiles.items()}
        ),
        content=content_fingerprint({"records": rows}),
        fields=profiles,
        record_count=len(rows),
        container_tokens=sorted(node_tokens(scopes[0].root))[:24] if container else [],
        container_tag=scopes[0].root.name if container else None,
    )
    return ExtractedPage(rows, evidence, profile, issues, counts)
