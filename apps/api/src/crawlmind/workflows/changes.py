"""Compare bounded authoritative observations and persist change events."""

from dataclasses import dataclass
from decimal import Decimal
from typing import cast
from uuid import UUID

from pydantic import JsonValue
from sqlalchemy import Text, func, select
from sqlalchemy import cast as sql_cast
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.config import Settings
from crawlmind.database.models import (
    RunRecordObservation,
    ScrapingJob,
    ScrapingJobVersion,
    ScrapingRun,
    utc_now,
)
from crawlmind.database.workflows import (
    ChangeEvent,
    MonitoringBaseline,
    MonitoringRule,
    WorkflowNodeRun,
    WorkflowRun,
)
from crawlmind.records.normalization import content_fingerprint

from .message import public_source_url
from .processing import Row, WorkflowFailure, number
from .schemas import ChangeConfig, Rule, WorkflowData


@dataclass(frozen=True, slots=True)
class Observation:
    record_id: UUID
    data: Row
    source_url: str
    grounded: bool


async def observations(
    session: AsyncSession,
    settings: Settings,
    owner: UUID,
    source_run: UUID,
) -> list[Observation]:
    conditions = (
        RunRecordObservation.run_id == source_run,
        ScrapingJob.owner_id == owner,
    )
    totals = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(
                    func.sum(func.octet_length(sql_cast(RunRecordObservation.observed_data, Text))),
                    0,
                ),
            )
            .select_from(RunRecordObservation)
            .join(ScrapingRun, ScrapingRun.id == RunRecordObservation.run_id)
            .join(ScrapingJob, ScrapingJob.id == ScrapingRun.job_id)
            .where(*conditions)
        )
    ).one()
    if totals[0] > settings.workflow_max_records or totals[1] > settings.workflow_max_output_bytes:
        raise WorkflowFailure("workflow_observation_limit")
    results = await session.execute(
        select(
            RunRecordObservation.record_id,
            RunRecordObservation.observed_data,
            RunRecordObservation.source_url,
            RunRecordObservation.extraction_evidence != {},
        )
        .join(ScrapingRun, ScrapingRun.id == RunRecordObservation.run_id)
        .join(ScrapingJob, ScrapingJob.id == ScrapingRun.job_id)
        .where(*conditions)
        .order_by(RunRecordObservation.record_id)
    )
    return [
        Observation(record_id, data, url, bool(grounded))
        for record_id, data, url, grounded in results
    ]


def compatible(
    old: Row, new: Row, field: str, override: tuple[str | None, str | None] = (None, None)
) -> bool:
    for kind, custom in zip(("currency", "unit"), override, strict=True):
        key = custom or (
            f"{field}_{kind}" if f"{field}_{kind}" in old or f"{field}_{kind}" in new else kind
        )
        before, after = old.get(key), new.get(key)
        if before != after or (custom and (before is None or after is None)):
            return False
    return True


def differences(old: Row, new: Row, field: str) -> tuple[Decimal | None, Decimal | None]:
    earlier, current = number(old.get(field)), number(new.get(field))
    if earlier is None or current is None or not compatible(old, new, field):
        return None, None
    absolute = current - earlier
    return absolute, absolute * 100 / abs(earlier) if earlier else None


def matches_rule(rule: Rule, kind: str, field: str | None, old: Row, new: Row) -> bool:
    if rule.field is not None and rule.field != field:
        return False
    comparison = rule.comparison
    if comparison == "any":
        return True
    if comparison in {"added", "removed"}:
        return comparison == kind
    if field is None or kind != "modified":
        return False
    before, after = old.get(field), new.get(field)
    if comparison == "available":
        return before is None and after is not None
    if comparison == "unavailable":
        return before is not None and after is None
    if comparison == "string":
        return isinstance(before, str) and isinstance(after, str)
    if not compatible(old, new, field, (rule.currency_field, rule.unit_field)):
        return False
    delta, percent = differences(old, new, field)
    value = percent if comparison.startswith("percentage") else delta
    threshold = number(rule.threshold)
    if value is None or threshold is None:
        return False
    return (
        (value > 0 and value >= threshold)
        if comparison.endswith("increase")
        else (value < 0 and -value >= threshold)
    )


async def detect(
    session: AsyncSession,
    settings: Settings,
    run: WorkflowRun,
    node: WorkflowNodeRun,
    data: WorkflowData,
    config: ChangeConfig,
) -> WorkflowData:
    source = await session.get(ScrapingRun, data.source_run_id) if data.source_run_id else None
    if source is None or source.job_id != data.job_id:
        raise WorkflowFailure("comparison_requires_one_scrape")
    job = await session.get(ScrapingJob, source.job_id)
    if job is None or job.owner_id != run.owner_id:
        raise WorkflowFailure("comparison_source_unavailable")
    result = WorkflowData(kind="changes", job_id=source.job_id, source_run_id=source.id)
    if source.status != "succeeded":
        return result
    current = {
        item.record_id: item
        for item in await observations(session, settings, run.owner_id, source.id)
    }
    if not current:
        return result
    version = await session.get(ScrapingJobVersion, source.job_version_id)
    pagination = (version.configuration.get("pagination") or {}) if version else {}
    complete = (
        config.complete_single_page_scope
        and source.pages_processed == 1
        and pagination.get("max_pages", 1) == 1
        and pagination.get("crawl_depth", 0) == 0
        and len({item.source_url for item in current.values()}) == 1
    )
    baseline = await session.scalar(
        select(MonitoringBaseline)
        .where(
            MonitoringBaseline.workflow_version_id == run.workflow_version_id,
            MonitoringBaseline.node_id == node.node_id,
            MonitoringBaseline.job_version_id == source.job_version_id,
        )
        .with_for_update()
    )
    if baseline is None:
        session.add(
            MonitoringBaseline(
                workflow_version_id=run.workflow_version_id,
                node_id=node.node_id,
                job_version_id=source.job_version_id,
                source_run_id=source.id,
                complete_scope=complete,
            )
        )
        return result
    previous_id = baseline.source_run_id
    previous_run = await session.get(ScrapingRun, previous_id)
    if previous_run is None or previous_run.created_at >= source.created_at:
        return result
    previous = {
        item.record_id: item
        for item in await observations(session, settings, run.owner_id, previous_id)
    }
    rules = [
        (str(item.id), Rule.model_validate(item.rule))
        for item in (
            await session.scalars(
                select(MonitoringRule)
                .where(
                    MonitoringRule.job_id == source.job_id,
                    MonitoringRule.owner_id == run.owner_id,
                    MonitoringRule.enabled.is_(True),
                )
                .limit(100)
            )
        ).all()
    ]
    attempts: list[tuple[UUID, str, str | None, Row, Row, str]] = []
    for record_id, current_row in current.items():
        old = previous.get(record_id)
        if old is None:
            attempts.append(
                (record_id, "added", None, {}, current_row.data, current_row.source_url)
            )
            continue
        names = config.fields or sorted(old.data.keys() | current_row.data.keys())
        for field in names:
            if old.data.get(field) != current_row.data.get(field):
                attempts.append(
                    (
                        record_id,
                        "modified",
                        field,
                        old.data,
                        current_row.data,
                        current_row.source_url,
                    )
                )
                if len(attempts) > settings.workflow_max_records:
                    raise WorkflowFailure("workflow_change_limit")
    if (
        complete
        and baseline.complete_scope
        and (
            {item.source_url for item in previous.values()}
            == {item.source_url for item in current.values()}
        )
    ):
        attempts.extend(
            (key, "removed", None, old.data, {}, old.source_url)
            for key, old in previous.items()
            if key not in current
        )
    if len(attempts) > settings.workflow_max_records:
        raise WorkflowFailure("workflow_change_limit")
    for record_id, kind, field_name, before, new, url in attempts:
        delta, percent = differences(before, new, field_name) if field_name else (None, None)
        detail: Row = {
            "record_id": str(record_id),
            "change_type": kind,
            "field": field_name,
            "previous_value": before.get(field_name) if field_name else None,
            "current_value": new.get(field_name) if field_name else None,
            "absolute_change": str(delta) if delta is not None else None,
            "percentage_change": str(percent) if percent is not None else None,
            "title": new.get("title") or before.get("title"),
            "source_url": public_source_url(url),
            "detected_at": utc_now().isoformat(),
            "matched_rules": cast(
                JsonValue,
                [key for key, rule in rules if matches_rule(rule, kind, field_name, before, new)],
            ),
        }
        session.add(
            ChangeEvent(
                owner_id=run.owner_id,
                job_id=source.job_id,
                source_run_id=source.id,
                previous_run_id=previous_id,
                node_run_id=node.id,
                record_id=record_id,
                field=field_name,
                change_type=kind,
                event_hash=content_fingerprint(
                    {
                        "node": str(node.id),
                        "record": str(record_id),
                        "field": field_name,
                        "kind": kind,
                    }
                ),
                detail=detail,
            )
        )
        result.rows.append(detail)
    baseline.source_run_id, baseline.complete_scope, baseline.checked_at = (
        source.id,
        complete,
        utc_now(),
    )
    result.amount = len(result.rows)
    return result
