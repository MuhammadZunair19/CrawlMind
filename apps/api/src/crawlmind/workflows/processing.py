"""Bounded declarative record operations with no user code execution."""

import csv
import io
import json
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from operator import ge, gt, le, lt
from typing import Any

from pydantic import JsonValue

from crawlmind.records.export import protect_csv_cell
from crawlmind.records.normalization import content_fingerprint

from .schemas import (
    AggregateConfig,
    ConditionConfig,
    DedupConfig,
    ExportConfig,
    FieldCheck,
    FilterConfig,
    NodeConfig,
    Predicate,
    TransformConfig,
    ValidateConfig,
    ValueType,
    WorkflowData,
)

Row = dict[str, JsonValue]


class WorkflowFailure(Exception):
    """Safe failure code for persistent events and API responses."""

    def __init__(self, code: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


def number(value: Any) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        return None
    if isinstance(value, str) and len(value) > 100:
        return None
    try:
        found = Decimal(str(value))
    except InvalidOperation:
        return None
    return found if found.is_finite() and (not found or -100 <= found.adjusted() <= 100) else None


def match_values(actual: JsonValue, predicate: Predicate) -> bool:
    op, desired = predicate.operator, predicate.value
    if op == "is_null":
        return actual is None
    if op == "is_not_null":
        return actual is not None
    if op == "contains":
        return isinstance(actual, str) and isinstance(desired, str) and desired in actual
    if isinstance(desired, bool):
        equal = isinstance(actual, bool) and actual == desired
    elif isinstance(desired, int | float):
        equal = number(actual) == number(desired)
    else:
        equal = actual == desired
    if op in {"eq", "ne"}:
        return equal if op == "eq" else not equal
    compare = {"gt": gt, "gte": ge, "lt": lt, "lte": le}[op]
    left, right = number(actual), number(desired)
    if isinstance(desired, str) and isinstance(actual, str):
        return bool(compare(actual, desired))
    return bool(left is not None and right is not None and compare(left, right))


def as_date(value: JsonValue) -> date:
    if not isinstance(value, str):
        raise WorkflowFailure("invalid_date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        try:
            return datetime.fromisoformat(value).date()
        except ValueError as exc:
            raise WorkflowFailure("invalid_date") from exc


def convert(value: JsonValue, kind: ValueType) -> JsonValue:
    if value is None:
        return None
    if kind == "string" and isinstance(value, str | int | float | bool):
        return str(value)
    if kind == "url":
        from urllib.parse import urlsplit

        if isinstance(value, str):
            target = urlsplit(value)
            if target.scheme in {"http", "https"} and target.hostname and target.username is None:
                return value
    if kind == "date":
        return as_date(value).isoformat()
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.casefold() in {"true", "false"}:
            return value.casefold() == "true"
    if kind in {"integer", "number"}:
        numeric = number(value)
        if numeric is not None and (kind != "integer" or numeric == numeric.to_integral_value()):
            return int(numeric) if kind == "integer" else str(numeric)
    raise WorkflowFailure("incompatible_field_type")


def check_field(row: Row, check: FieldCheck) -> bool:
    value = row.get(check.field)
    if value is None:
        return not check.required
    if check.value_type:
        try:
            if check.value_type == "string" and not isinstance(value, str):
                return False
            if check.value_type == "boolean" and not isinstance(value, bool):
                return False
            convert(value, check.value_type)
        except WorkflowFailure:
            return False
    if check.allowed and not any(
        type(value) is type(item) and value == item for item in check.allowed
    ):
        return False
    bounds = (number(check.minimum), number(check.maximum))
    if any(bound is not None for bound in bounds):
        current = number(value)
        if current is None:
            return False
        if (bounds[0] is not None and current < bounds[0]) or (
            bounds[1] is not None and current > bounds[1]
        ):
            return False
    return True


def transform(row: Row, config: TransformConfig) -> Row:
    selected = (
        {key: row[key] for key in config.select if key in row} if config.select else dict(row)
    )
    for key in config.remove:
        selected.pop(key, None)
    result: Row = {}
    for key, value in selected.items():
        new_key = config.rename.get(key, key)
        if new_key in result:
            raise WorkflowFailure("duplicate_output_field")
        result[new_key] = value
    for key in config.trim:
        if isinstance(value := result.get(key), str):
            result[key] = value.strip()
    for key in config.lowercase:
        if isinstance(value := result.get(key), str):
            result[key] = value.lower()
    for key, kind in config.convert.items():
        if key in result:
            result[key] = convert(result[key], kind)
    for key, date_format in config.date_formats.items():
        if (value := result.get(key)) is not None:
            iso = as_date(value).isoformat()
            result[key] = (
                iso if date_format == "iso" else iso[:7] if date_format == "year_month" else iso[:4]
            )
    for calc in config.calculations:
        numeric, operand = number(result.get(calc.field)), number(calc.value)
        if numeric is None or operand is None or (calc.operator == "divide" and not operand):
            raise WorkflowFailure("invalid_arithmetic")
        if calc.operator == "add":
            computed = numeric + operand
        elif calc.operator == "subtract":
            computed = numeric - operand
        elif calc.operator == "multiply":
            computed = numeric * operand
        else:
            computed = numeric / operand
        result[calc.output] = str(computed)
    return result


def aggregate(rows: list[Row], config: AggregateConfig) -> list[Row]:
    groups: dict[str, tuple[Row, list[Row]]] = {}
    for row in rows:
        group = {field: row.get(field) for field in config.group_by}
        groups.setdefault(content_fingerprint(group), (group, []))[1].append(row)
    if not groups and not config.group_by:
        groups["all"] = ({}, [])
    values: list[Row] = []
    for group, members in groups.values():
        if config.operation == "count":
            values.append({**group, config.output: len(members)})
            continue
        numeric = [number(row.get(config.field or "")) for row in members]
        if any(item is None for item in numeric):
            raise WorkflowFailure("invalid_aggregation_field")
        usable = [item for item in numeric if item is not None]
        result: Decimal | None = None
        if config.operation == "sum":
            result = sum(usable, Decimal(0))
        elif config.operation == "average" and usable:
            result = sum(usable, Decimal(0)) / len(usable)
        elif usable:
            result = min(usable) if config.operation == "min" else max(usable)
        values.append({**group, config.output: str(result) if result is not None else None})
    return values


def input_rows(datas: list[WorkflowData], max_records: int) -> WorkflowData:
    if not datas:
        return WorkflowData(kind="trigger")
    if sum(len(data.rows) for data in datas) > max_records:
        raise WorkflowFailure("workflow_record_limit")
    rows: list[Row] = []
    grounded: list[bool] = []
    for data in datas:
        rows.extend(data.rows)
        grounded.extend(data.grounded or [False] * len(data.rows))
    run_ids = {data.source_run_id for data in datas}
    job_ids = {data.job_id for data in datas}
    return WorkflowData(
        kind=datas[0].kind,
        rows=rows,
        grounded=grounded,
        source_run_id=datas[0].source_run_id if len(run_ids) == 1 else None,
        job_id=datas[0].job_id if len(job_ids) == 1 else None,
        amount=len(rows),
    )


def process(node: NodeConfig, data: WorkflowData) -> WorkflowData:
    picked: list[Row] = []
    grounded: list[bool] = []
    only: Callable[[Row, bool], bool]
    if node.type in {"manual_trigger", "schedule_trigger"}:
        return WorkflowData(kind="trigger")
    if node.type == "condition":
        condition = ConditionConfig.model_validate(node.config)
        rule = condition.predicate
        verdict = (
            match_values(len(data.rows), rule)
            if condition.subject == "count"
            else any(match_values(row.get(rule.field), rule) for row in data.rows)
        )
        return data.model_copy(update={"branch": "true" if verdict else "false"})
    if node.type == "transform":
        config = TransformConfig.model_validate(node.config)
        return data.model_copy(update={"rows": [transform(row, config) for row in data.rows]})
    if node.type == "aggregate":
        picked = aggregate(data.rows, AggregateConfig.model_validate(node.config))
        return data.model_copy(update={"rows": picked, "amount": len(picked), "grounded": []})
    if node.type == "filter":
        predicate = FilterConfig.model_validate(node.config).predicate

        def only(row: Row, _evidence: bool) -> bool:
            return match_values(row.get(predicate.field), predicate)
    elif node.type == "validate":
        validation = ValidateConfig.model_validate(node.config)

        def only(row: Row, evidence: bool) -> bool:
            valid = (not validation.require_evidence or evidence) and all(
                check_field(row, check) for check in validation.checks
            )
            if not valid and validation.on_invalid == "fail":
                raise WorkflowFailure("record_validation_failed")
            return valid
    elif node.type == "deduplicate":
        identities = DedupConfig.model_validate(node.config).identity_fields
        seen: set[str] = set()

        def only(row: Row, _evidence: bool) -> bool:
            if identities and any(row.get(field) is None for field in identities):
                raise WorkflowFailure("missing_identity")
            key = content_fingerprint(
                {field: row[field] for field in identities} if identities else row
            )
            if key in seen:
                return False
            seen.add(key)
            return True
    else:
        raise WorkflowFailure("unsupported_node")
    for row, evidence in zip(data.rows, data.grounded or [False] * len(data.rows), strict=True):
        if only(row, evidence):
            picked.append(row)
            grounded.append(evidence)
    return data.model_copy(update={"rows": picked, "grounded": grounded, "amount": len(picked)})


def export(node: NodeConfig, rows: list[Row], max_bytes: int) -> bytes:
    selected = ExportConfig.model_validate(node.config).fields
    fields = selected or sorted({key for row in rows for key in row})
    if node.type == "json":
        output = json.dumps(
            {
                "metadata": {"count": len(rows)},
                "records": [{field: row.get(field) for field in fields} for row in rows],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    else:
        stream = io.StringIO(newline="")
        writer = csv.writer(stream)
        writer.writerow([protect_csv_cell(field) for field in fields])
        for row in rows:
            writer.writerow(
                [
                    json.dumps(value, ensure_ascii=False, separators=(",", ":"))
                    if isinstance(value, dict | list)
                    else protect_csv_cell(value)
                    for value in (row.get(field) for field in fields)
                ]
            )
            if stream.tell() > max_bytes:
                raise WorkflowFailure("workflow_output_limit")
        output = stream.getvalue().encode("utf-8")
    if len(output) > max_bytes:
        raise WorkflowFailure("workflow_output_limit")
    return output
