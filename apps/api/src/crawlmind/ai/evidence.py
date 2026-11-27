"""Bounded DOM evidence and deterministic field verification."""

import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from typing import Any
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment, Tag

from crawlmind.ai.provider import AIError
from crawlmind.ai.schemas import EvidenceValue, ProposedField, SelectorCandidate
from crawlmind.jobs.schemas import FieldFormat
from crawlmind.records.normalization import normalize_record, normalize_value
from crawlmind.scraping.errors import ExtractionValidationError
from crawlmind.scraping.extraction import convert_value
from crawlmind.scraping.models import FieldEvidence, ValueType

_ATTRIBUTES = frozenset(
    {
        "id",
        "class",
        "href",
        "src",
        "alt",
        "title",
        "content",
        "name",
        "property",
        "itemprop",
        "datetime",
    }
)
_PRIVATE_TAGS = {"script", "style", "template", "iframe", "object", "noscript", "form", "svg"}
_CSS = re.compile(r"[a-zA-Z0-9_# .>\[\]=\-'\"]{1,160}\Z")
_XPATH = re.compile(
    r"(?:\.?//|/)(?:[a-zA-Z][a-zA-Z0-9_-]*|\*(?=\[))"
    r"(?:\[@[a-zA-Z][a-zA-Z0-9_-]*=(?:'[^'\n]{1,60}'|\"[^\"\n]{1,60}\")\])?"
    r"(?:/[a-zA-Z][a-zA-Z0-9_-]*){0,4}\Z"
)
_MONEY = re.compile(
    r"(?:USD|EUR|GBP|[\$€£])?\s*([+-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]+)?)"
    r"\s*(?:USD|EUR|GBP|[\$€£])?\Z"
)


@dataclass(frozen=True, slots=True)
class Evidence:
    id: str
    tag: str
    parent: str
    text: str
    attributes: dict[str, str]


@dataclass(frozen=True, slots=True)
class Section:
    html: str
    evidence: dict[str, Evidence]
    original_bytes: int
    processed_bytes: int
    truncated: bool

    def context(self, fields: list[ProposedField], budget: int) -> list[dict[str, Any]]:
        words = set(
            re.findall(r"[a-z0-9]+", " ".join(f.name + " " + f.description for f in fields).lower())
        )
        ranked = sorted(
            self.evidence.values(),
            key=lambda item: len(
                words.intersection(re.findall(r"[a-z0-9]+", json.dumps(asdict(item)).lower()))
            ),
            reverse=True,
        )
        selected = []
        for entry in ranked:
            payload = asdict(entry)
            size = len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()) + 1
            if size <= budget:
                selected.append(payload)
                budget -= size
        return selected


def validate_selector(candidate: SelectorCandidate) -> None:
    pattern = _CSS if candidate.kind == "css" else _XPATH
    if (
        not pattern.fullmatch(candidate.selector)
        or candidate.selector.count("[") > 3
        or len(candidate.selector.replace(">", " ").split()) > 6
    ):
        raise AIError("ai_selector_rejected", "Selector uses unsupported syntax")
    if candidate.attribute is not None and candidate.attribute not in _ATTRIBUTES:
        raise AIError("ai_selector_rejected", "Selector attribute is outside the allowlist")


def sections(html: str, max_bytes: int, container: str | None = None) -> list[Section]:
    raw = html.encode()
    prefix = raw[:max_bytes]
    if len(raw) > max_bytes:
        last_close = max(
            (m.end() for m in re.finditer(rb"</[a-zA-Z][\w:-]*\s*>", prefix)), default=0
        )
        prefix = prefix[:last_close]
    soup = BeautifulSoup(prefix.decode(errors="ignore"), "lxml")
    for comment in soup.find_all(string=lambda value: isinstance(value, Comment)):
        comment.extract()
    ids: dict[int, str] = {}
    entries: dict[int, Evidence] = {}
    for index, tag in enumerate(soup.find_all(True)):
        if tag.decomposed or tag.name is None:
            continue
        inline = str(tag.get("style", "")).lower().replace(" ", "")
        if (
            tag.name in _PRIVATE_TAGS
            or tag.has_attr("hidden")
            or tag.get("aria-hidden") == "true"
            or tag.get("type") == "hidden"
            or "display:none" in inline
            or "visibility:hidden" in inline
        ):
            tag.decompose()
            continue
        tag.attrs = {key: value for key, value in tag.attrs.items() if key in _ATTRIBUTES}
        ids[id(tag)] = f"e{index}"
    for tag in soup.find_all(True, limit=3000):
        attributes = {}
        for key, value in tag.attrs.items():
            attribute = " ".join(value) if isinstance(value, list) else str(value)
            if len(attribute) <= 350:
                attributes[key] = attribute
        direct = " ".join(str(s) for s in tag.find_all(string=True, recursive=False))
        visible = " ".join((tag.get_text(" ") if not tag.find(True) else direct).split())
        entries[id(tag)] = Evidence(
            ids[id(tag)],
            tag.name,
            ids.get(id(tag.parent), ""),
            visible if len(visible) <= 350 else "",
            attributes,
        )
    roots: list[Tag] = [soup]
    if container is not None:
        validate_selector(SelectorCandidate(field="record", selector=container, kind="css"))
        try:
            roots = soup.select(container, limit=13)
        except (ValueError, NotImplementedError) as exc:
            raise AIError("ai_selector_rejected", "Invalid record container selector") from exc
        if not roots or len(roots) > 12:
            raise AIError(
                "ai_context_limit", "Record container must match between 1 and 12 elements"
            )
        selected = {id(root) for root in roots}
        if any(id(parent) in selected for root in roots for parent in root.parents):
            raise AIError("ai_selector_rejected", "Record containers must not overlap")
    result = []
    for root in roots:
        rendered = str(root)
        evidence = {
            entry.id: entry
            for tag in (root, *root.find_all(True, limit=3000))
            if (entry := entries.get(id(tag))) is not None and (entry.text or entry.attributes)
        }
        result.append(
            Section(
                rendered,
                evidence,
                len(raw),
                len(rendered.encode()),
                len(raw) > max_bytes or len(entries) >= 3000,
            )
        )
    return result


def normalized_field(raw: str, field: ProposedField, url: str) -> Any:
    if field.data_type == ValueType.URL and (
        not raw.strip() or urlsplit(urljoin(url, raw)).username is not None
    ):
        raise ValueError("unsupported URL evidence")
    if field.format == FieldFormat.MONEY:
        match = _MONEY.fullmatch(raw.strip())
        if not match:
            raise ValueError("ambiguous monetary evidence")
        value = Decimal(match[1].replace(",", ""))
    else:
        value = convert_value(raw, field.data_type, url)
    return normalize_record(
        {field.name: value}, {field.name: field.format} if field.format else {}
    )[field.name]


def verify(
    candidate: EvidenceValue, field: ProposedField, evidence: dict[str, Evidence], url: str
) -> tuple[Any, FieldEvidence] | None:
    entry = evidence.get(candidate.evidence_id)
    if entry is None:
        return None
    source = entry.attributes.get(candidate.attribute, "") if candidate.attribute else entry.text
    if not source or normalize_value(candidate.snippet) != normalize_value(source):
        return None
    if isinstance(candidate.value, bool) and field.data_type != ValueType.BOOLEAN:
        return None
    if field.data_type in {ValueType.STRING, ValueType.URL} and not isinstance(
        candidate.value, str
    ):
        return None
    try:
        expected = normalized_field(source, field, url)
        actual = normalized_field(str(candidate.value), field, url)
    except (ValueError, ExtractionValidationError, ArithmeticError):
        return None
    if type(actual) is not type(expected) or actual != expected:
        return None
    return actual, FieldEvidence(
        selector=entry.id,
        source="ai_evidence",
        snippet=source,
        confidence=1.0,
    )
