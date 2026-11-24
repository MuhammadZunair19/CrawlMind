"""Bounded export serializers with spreadsheet-injection protection."""

import csv
import io
import json
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID


class ExportableRecord(Protocol):
    @property
    def id(self) -> UUID: ...

    @property
    def job_id(self) -> UUID: ...

    @property
    def source_url(self) -> str: ...

    @property
    def canonical_source_url(self) -> str: ...

    @property
    def record_key(self) -> str: ...

    @property
    def content_hash(self) -> str: ...

    @property
    def schema_version(self) -> int: ...

    @property
    def first_seen_at(self) -> datetime: ...

    @property
    def last_seen_at(self) -> datetime: ...

    @property
    def data(self) -> dict[str, Any]: ...


class ExportLimitError(ValueError):
    pass


def protect_csv_cell(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    if value.startswith(("\t", "\r")) or value.lstrip().startswith(("=", "+", "-", "@")):
        return f"'{value}"
    return value


def _csv_value(value: Any) -> Any:
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return protect_csv_cell(value)


def _base_record(record: ExportableRecord) -> dict[str, Any]:
    return {
        "id": str(record.id),
        "job_id": str(record.job_id),
        "source_url": record.source_url,
        "canonical_source_url": record.canonical_source_url,
        "record_key": record.record_key,
        "content_hash": record.content_hash,
        "schema_version": record.schema_version,
        "first_seen_at": record.first_seen_at.isoformat(),
        "last_seen_at": record.last_seen_at.isoformat(),
        "data": record.data,
    }


def serialize_csv(records: Sequence[ExportableRecord], max_bytes: int) -> bytes:
    data_keys = sorted({key for record in records for key in record.data})
    columns = [
        "id",
        "job_id",
        "source_url",
        "canonical_source_url",
        "record_key",
        "content_hash",
        "schema_version",
        "first_seen_at",
        "last_seen_at",
        *[f"data.{key}" for key in data_keys],
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(
        output, fieldnames=columns, extrasaction="ignore", lineterminator="\r\n"
    )
    writer.writeheader()
    for record in records:
        base = _base_record(record)
        base.pop("data")
        base.update({f"data.{key}": _csv_value(record.data.get(key)) for key in data_keys})
        writer.writerow({key: _csv_value(value) for key, value in base.items()})
        if output.tell() > max_bytes:
            raise ExportLimitError("CSV export exceeds configured byte limit")
    encoded = output.getvalue().encode("utf-8")
    if len(encoded) > max_bytes:
        raise ExportLimitError("CSV export exceeds configured byte limit")
    return encoded


def serialize_json(records: Sequence[ExportableRecord], max_bytes: int) -> bytes:
    payload = {
        "metadata": {"count": len(records)},
        "records": [_base_record(record) for record in records],
    }
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > max_bytes:
        raise ExportLimitError("JSON export exceeds configured byte limit")
    return encoded
