from pathlib import Path

import pytest
from pydantic import ValidationError

from crawlmind.scraping.errors import ExtractionValidationError
from crawlmind.scraping.extraction import content_hash, extract
from crawlmind.scraping.models import (
    ExtractionField,
    ExtractionSchema,
    SelectorKind,
    ValueType,
)


def schema() -> ExtractionSchema:
    return ExtractionSchema(
        fields=[
            ExtractionField(name="title", selector=".product h2"),
            ExtractionField(
                name="price",
                selector="//article[contains(@class, 'product')]/span[@class='price']/text()",
                selector_kind=SelectorKind.XPATH,
                value_type=ValueType.NUMBER,
            ),
            ExtractionField(
                name="url",
                selector=".detail",
                attribute="href",
                value_type=ValueType.URL,
            ),
            ExtractionField(
                name="description", selector="description", selector_kind=SelectorKind.METADATA
            ),
        ]
    )


def test_extracts_css_xpath_metadata_and_typed_url(fixture_dir: Path) -> None:
    page = (fixture_dir / "catalog" / "page1.html").read_text(encoding="utf-8")

    data, evidence = extract(page, schema(), base_url="https://example.com/catalog/")

    assert data == {
        "title": "Alpha Book",
        "price": 12.5,
        "url": "https://example.com/products/alpha",
        "description": "Controlled CrawlMind fixture",
    }
    assert evidence["price"][0].confidence == 1.0
    assert len(content_hash(page)) == 64


def test_required_missing_field_is_rejected() -> None:
    requested = ExtractionSchema(fields=[ExtractionField(name="missing", selector=".absent")])

    with pytest.raises(ExtractionValidationError, match="required field"):
        extract("<html><body></body></html>", requested, base_url="https://example.com/")


def test_optional_missing_field_is_null() -> None:
    requested = ExtractionSchema(
        fields=[ExtractionField(name="missing", selector=".absent", required=False)]
    )

    data, evidence = extract(
        "<html><body></body></html>", requested, base_url="https://example.com/"
    )

    assert data == {"missing": None}
    assert evidence == {"missing": []}


def test_duplicate_field_names_are_rejected() -> None:
    with pytest.raises(ValidationError, match="unique"):
        ExtractionSchema(
            fields=[
                ExtractionField(name="same", selector="h1"),
                ExtractionField(name="same", selector="h2"),
            ]
        )
