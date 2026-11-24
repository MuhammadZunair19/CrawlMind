from datetime import UTC, datetime
from decimal import Decimal

import pytest

from crawlmind.jobs.schemas import FieldFormat
from crawlmind.records.normalization import (
    NormalizationError,
    canonical_json,
    content_fingerprint,
    normalize_record,
    normalize_value,
    record_identity,
)


def test_recursive_unicode_whitespace_and_numeric_normalization() -> None:
    assert normalize_value({"z": "  cafe\u0301\nshop ", "a": 1.0, "ok": True}) == {
        "a": 1,
        "ok": True,
        "z": "café shop",
    }


def test_field_formats_are_deterministic_and_decimal_safe() -> None:
    normalized = normalize_record(
        {
            "price": Decimal("12.5000"),
            "published": "2026-11-24",
            "observed": "2026-11-24T12:00:00+05:00",
            "url": "HTTPS://Example.COM:443/item#details",
        },
        {
            "price": FieldFormat.MONEY,
            "published": FieldFormat.DATE,
            "observed": FieldFormat.DATETIME,
            "url": FieldFormat.URL,
        },
    )

    assert normalized == {
        "observed": "2026-11-24T07:00:00Z",
        "price": "12.5",
        "published": "2026-11-24",
        "url": "https://example.com/item",
    }


def test_identity_and_content_fingerprints_are_separate() -> None:
    first = {"sku": "A-1", "price": "10"}
    changed = {"sku": "A-1", "price": "9"}

    assert record_identity(first, ["sku"], "https://example.com/a") == record_identity(
        changed, ["sku"], "https://example.com/a"
    )
    assert content_fingerprint(first) != content_fingerprint(changed)
    assert canonical_json({"b": 2, "a": 1}) == '{"a":1,"b":2}'


def test_source_url_is_documented_identity_fallback() -> None:
    assert record_identity({}, [], "https://example.com/a") != record_identity(
        {}, [], "https://example.com/b"
    )


def test_nonfinite_values_are_rejected() -> None:
    with pytest.raises(NormalizationError, match="non-finite"):
        normalize_value(float("nan"))


def test_datetime_without_timezone_is_treated_as_utc() -> None:
    value = normalize_record(
        {"when": datetime(2026, 11, 24, 10, 30)}, {"when": FieldFormat.DATETIME}
    )
    assert value["when"] == datetime(2026, 11, 24, 10, 30, tzinfo=UTC).isoformat().replace(
        "+00:00", "Z"
    )
