import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from crawlmind.database.models import ExtractedRecord
from crawlmind.records.export import (
    ExportLimitError,
    protect_csv_cell,
    serialize_csv,
    serialize_json,
)


def record() -> ExtractedRecord:
    now = datetime.now(UTC)
    return ExtractedRecord(
        id=uuid4(),
        job_id=uuid4(),
        first_seen_run_id=uuid4(),
        last_seen_run_id=uuid4(),
        source_url="https://example.com/1",
        canonical_source_url="https://example.com/1",
        record_key="a" * 64,
        content_hash="b" * 64,
        data={"safe": "hello, world", "danger": '=HYPERLINK("bad")'},
        extraction_evidence={},
        schema_version=1,
        first_seen_at=now,
        last_seen_at=now,
    )


@pytest.mark.parametrize("value", ["=1+1", "+cmd", "-2", "@SUM(A1)", " \t=1", "\tformula"])
def test_csv_formula_injection_is_neutralized(value: str) -> None:
    assert str(protect_csv_cell(value)).startswith("'")


def test_csv_has_stable_columns_and_escaping() -> None:
    text = serialize_csv([record()], 100_000).decode("utf-8")

    assert "data.danger,data.safe" in text.splitlines()[0]
    assert "'=HYPERLINK" in text
    assert '"hello, world"' in text


def test_json_export_has_metadata_and_real_data() -> None:
    payload = json.loads(serialize_json([record()], 100_000))

    assert payload["metadata"] == {"count": 1}
    assert payload["records"][0]["data"]["safe"] == "hello, world"


def test_export_size_is_bounded() -> None:
    with pytest.raises(ExportLimitError):
        serialize_json([record()], 10)
