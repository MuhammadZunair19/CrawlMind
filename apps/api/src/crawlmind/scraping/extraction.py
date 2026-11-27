"""Deterministic CSS, XPath, and metadata extraction."""

import re
from hashlib import sha256
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag
from lxml import etree, html
from pydantic import HttpUrl, TypeAdapter, ValidationError

from crawlmind.scraping.errors import ExtractionValidationError
from crawlmind.scraping.models import (
    ExtractionField,
    ExtractionSchema,
    FieldEvidence,
    SelectorKind,
    ValueType,
)


def content_hash(content: str) -> str:
    return sha256(content.encode("utf-8")).hexdigest()


def convert_value(value: str, value_type: ValueType, base_url: str) -> Any:
    cleaned = " ".join(value.split())
    try:
        if value_type is ValueType.STRING:
            return cleaned
        if value_type is ValueType.INTEGER:
            return TypeAdapter(int).validate_python(cleaned)
        if value_type is ValueType.NUMBER:
            return TypeAdapter(float).validate_python(cleaned)
        if value_type is ValueType.BOOLEAN:
            lowered = cleaned.lower()
            if lowered in {"true", "yes", "1", "available", "in stock"}:
                return True
            if lowered in {"false", "no", "0", "unavailable", "out of stock"}:
                return False
            raise ValueError("not a recognized boolean")
        if value_type is ValueType.URL:
            return str(TypeAdapter(HttpUrl).validate_python(urljoin(base_url, cleaned)))
    except (ValidationError, ValueError) as exc:
        raise ExtractionValidationError(
            f"value {cleaned!r} is not valid for type {value_type.value}"
        ) from exc
    raise AssertionError("unreachable value type")


def _tag_value(tag: Tag, field: ExtractionField) -> str | None:
    if field.attribute:
        value = tag.get(field.attribute)
        if isinstance(value, list):
            return " ".join(str(item) for item in value)
        return None if value is None else str(value)
    return tag.get_text(" ", strip=True)


def _metadata_values(soup: BeautifulSoup, key: str) -> list[tuple[str, str]]:
    if key == "title":
        return [] if soup.title is None else [(soup.title.get_text(" ", strip=True), "<title>")]
    matches = soup.select(f'meta[name="{key}"], meta[property="{key}"], meta[property="og:{key}"]')
    return [
        (str(tag.get("content")), str(tag)[:500])
        for tag in matches
        if tag.get("content") is not None
    ]


def _css_values(soup: BeautifulSoup, field: ExtractionField) -> list[tuple[str, str]]:
    try:
        matches = soup.select(field.selector)
    except Exception as exc:
        raise ExtractionValidationError(f"invalid CSS selector for {field.name}") from exc
    return [
        (value, str(tag)[:500]) for tag in matches if (value := _tag_value(tag, field)) is not None
    ]


def _xpath_values(document: etree._Element, field: ExtractionField) -> list[tuple[str, str]]:
    matches = xpath_matches(document, field.selector, field.name)
    values: list[tuple[str, str]] = []
    for match in matches:
        if isinstance(match, etree._Element):
            if field.attribute:
                raw = match.get(field.attribute)
            else:
                raw = match.text_content() if hasattr(match, "text_content") else match.text
            source = etree.tostring(match, encoding="unicode")[:500]
        else:
            raw = str(match)
            source = raw[:500]
        if raw is not None:
            values.append((str(raw), source))
    return values


def xpath_matches(document: etree._Element, selector: str, field_name: str) -> list[Any]:
    try:
        raw_matches = document.xpath(selector)
    except etree.XPathError as exc:
        raise ExtractionValidationError(f"invalid XPath selector for {field_name}") from exc
    return list(raw_matches) if isinstance(raw_matches, list) else [raw_matches]


def extract(
    page_html: str, schema: ExtractionSchema, *, base_url: str
) -> tuple[dict[str, Any], dict[str, list[FieldEvidence]]]:
    """Extract and validate a document without executing page content."""

    soup = BeautifulSoup(page_html, "lxml")
    try:
        document = html.fromstring(page_html)
    except (etree.ParserError, ValueError) as exc:
        raise ExtractionValidationError("response is not parseable HTML") from exc
    data: dict[str, Any] = {}
    evidence: dict[str, list[FieldEvidence]] = {}
    errors: list[str] = []
    for field in schema.fields:
        if field.selector_kind is SelectorKind.CSS:
            candidates = _css_values(soup, field)
        elif field.selector_kind is SelectorKind.XPATH:
            candidates = _xpath_values(document, field)
        else:
            candidates = _metadata_values(soup, field.selector)
        if not candidates:
            if field.required:
                errors.append(f"required field {field.name!r} matched no values")
            else:
                data[field.name] = [] if field.multiple else None
            evidence[field.name] = []
            continue
        try:
            converted = [
                convert_value(value, field.value_type, base_url) for value, _ in candidates
            ]
        except ExtractionValidationError as exc:
            errors.append(f"field {field.name!r}: {exc}")
            continue
        data[field.name] = converted if field.multiple else converted[0]
        evidence[field.name] = [
            FieldEvidence(
                selector=field.selector,
                source=field.selector_kind.value,
                snippet=re.sub(r"\s+", " ", source)[:500],
                confidence=1.0,
            )
            for _, source in (candidates if field.multiple else candidates[:1])
        ]
    if errors:
        raise ExtractionValidationError("; ".join(errors))
    return data, evidence
