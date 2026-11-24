"""Deterministic normalization and exact SHA-256 fingerprints."""

import json
import math
import re
import unicodedata
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from typing import Any

from crawlmind.jobs.schemas import FieldFormat
from crawlmind.scraping.security import normalize_url

_WHITESPACE = re.compile(r"\s+")


class NormalizationError(ValueError):
    pass


def _decimal_text(value: Any) -> str:
    try:
        decimal = Decimal(str(value))
    except InvalidOperation as exc:
        raise NormalizationError(f"value {value!r} is not a valid decimal") from exc
    if not decimal.is_finite():
        raise NormalizationError("non-finite numeric values are forbidden")
    rendered = format(decimal.normalize(), "f")
    return "0" if rendered in {"-0", ""} else rendered


def _normalize_scalar(value: Any) -> Any:
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise NormalizationError("non-finite numeric values are forbidden")
        decimal = Decimal(str(value))
        return int(decimal) if decimal == decimal.to_integral() else float(decimal)
    if isinstance(value, Decimal):
        return _decimal_text(value)
    if isinstance(value, str):
        return _WHITESPACE.sub(" ", unicodedata.normalize("NFC", value)).strip()
    raise NormalizationError(f"unsupported record value type: {type(value).__name__}")


def _format_value(value: Any, field_format: FieldFormat | None) -> Any:
    if value is None or field_format is None or field_format is FieldFormat.TEXT:
        return normalize_value(value)
    if field_format is FieldFormat.MONEY:
        return _decimal_text(value)
    if field_format is FieldFormat.URL:
        if not isinstance(value, str):
            raise NormalizationError("URL-formatted fields must be strings")
        return normalize_url(value)
    if field_format is FieldFormat.DATE:
        try:
            if isinstance(value, datetime):
                parsed = value.date()
            else:
                parsed = value if isinstance(value, date) else date.fromisoformat(str(value))
        except ValueError as exc:
            raise NormalizationError(f"value {value!r} is not an ISO date") from exc
        return parsed.isoformat()
    if field_format is FieldFormat.DATETIME:
        try:
            parsed_datetime = (
                value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
            )
        except ValueError as exc:
            raise NormalizationError(f"value {value!r} is not an ISO datetime") from exc
        if parsed_datetime.tzinfo is None:
            parsed_datetime = parsed_datetime.replace(tzinfo=UTC)
        return parsed_datetime.astimezone(UTC).isoformat().replace("+00:00", "Z")
    raise AssertionError("unreachable field format")


def normalize_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): normalize_value(item) for key, item in sorted(value.items())}
    if isinstance(value, list | tuple):
        return [normalize_value(item) for item in value]
    return _normalize_scalar(value)


def normalize_record(data: dict[str, Any], field_formats: dict[str, FieldFormat]) -> dict[str, Any]:
    return {key: _format_value(data[key], field_formats.get(key)) for key in sorted(data)}


def canonical_json(value: Any) -> str:
    return json.dumps(
        normalize_value(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def content_fingerprint(data: dict[str, Any]) -> str:
    return sha256(canonical_json(data).encode("utf-8")).hexdigest()


def record_identity(
    data: dict[str, Any], identity_fields: list[str], canonical_source_url: str
) -> str:
    if identity_fields:
        missing = [name for name in identity_fields if data.get(name) is None]
        if missing:
            raise NormalizationError(f"identity fields have missing values: {missing}")
        identity: dict[str, Any] = {name: data[name] for name in sorted(identity_fields)}
    else:
        identity = {"canonical_source_url": canonical_source_url}
    return sha256(canonical_json(identity).encode("utf-8")).hexdigest()
