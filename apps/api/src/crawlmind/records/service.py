"""Record queries and PostgreSQL concurrency-safe upserts."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import Select, Text, cast, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from crawlmind.auth.ownership import owned_jobs
from crawlmind.database.models import ExtractedRecord, RunRecordObservation, utc_now
from crawlmind.jobs.errors import ResourceNotFoundError
from crawlmind.records.normalization import content_fingerprint, record_identity


@dataclass(frozen=True, slots=True)
class RecordSnapshot:
    id: UUID
    job_id: UUID
    first_seen_run_id: UUID
    last_seen_run_id: UUID
    source_url: str
    canonical_source_url: str
    record_key: str
    content_hash: str
    data: dict[str, Any]
    extraction_evidence: dict[str, Any]
    schema_version: int
    first_seen_at: datetime
    last_seen_at: datetime


async def upsert_record(
    session: AsyncSession,
    *,
    job_id: UUID,
    run_id: UUID,
    source_url: str,
    canonical_source_url: str,
    data: dict[str, Any],
    evidence: dict[str, Any],
    schema_version: int,
    identity_fields: list[str],
) -> tuple[UUID, bool]:
    now = utc_now()
    key = record_identity(data, identity_fields, canonical_source_url)
    fingerprint = content_fingerprint(data)
    statement = (
        insert(ExtractedRecord)
        .values(
            job_id=job_id,
            first_seen_run_id=run_id,
            last_seen_run_id=run_id,
            source_url=source_url,
            canonical_source_url=canonical_source_url,
            record_key=key,
            content_hash=fingerprint,
            data=data,
            extraction_evidence=evidence,
            schema_version=schema_version,
            first_seen_at=now,
            last_seen_at=now,
        )
        .on_conflict_do_update(
            constraint="uq_records_job_record_key",
            set_={
                "last_seen_run_id": run_id,
                "source_url": source_url,
                "canonical_source_url": canonical_source_url,
                "content_hash": fingerprint,
                "data": data,
                "extraction_evidence": evidence,
                "schema_version": schema_version,
                "last_seen_at": now,
            },
        )
        .returning(ExtractedRecord.id, ExtractedRecord.first_seen_run_id)
    )
    row = (await session.execute(statement)).one()
    record_id: UUID = row.id
    inserted = row.first_seen_run_id == run_id
    await session.execute(
        insert(RunRecordObservation)
        .values(
            run_id=run_id,
            record_id=record_id,
            source_url=source_url,
            observed_at=now,
            content_hash=fingerprint,
            observed_data=data,
            extraction_evidence=evidence,
            schema_version=schema_version,
        )
        .on_conflict_do_nothing(constraint="uq_observation_run_record")
    )
    return record_id, inserted


class RecordService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, record_id: UUID) -> ExtractedRecord:
        record = await self._session.get(ExtractedRecord, record_id)
        if record is None:
            raise ResourceNotFoundError("extracted record was not found")
        return record

    async def list(
        self,
        *,
        page: int,
        page_size: int,
        job_id: UUID | None,
        run_id: UUID | None,
        content_hash: str | None,
        seen_after: datetime | None,
        sort: str,
        order: str,
        limit_override: int | None = None,
        owner_id: UUID | None = None,
        search: str | None = None,
    ) -> tuple[list[ExtractedRecord | RecordSnapshot], int]:
        statement: Select[Any]
        if run_id is None:
            statement = select(ExtractedRecord)
        else:
            statement = select(ExtractedRecord, RunRecordObservation).join(
                RunRecordObservation, RunRecordObservation.record_id == ExtractedRecord.id
            )
        count_statement = select(func.count(func.distinct(ExtractedRecord.id))).select_from(
            ExtractedRecord
        )
        if run_id is not None:
            count_statement = count_statement.join(
                RunRecordObservation, RunRecordObservation.record_id == ExtractedRecord.id
            )
        conditions: list[ColumnElement[bool]] = []
        if owner_id is not None:
            conditions.append(ExtractedRecord.job_id.in_(owned_jobs(owner_id)))
        if search:
            values = RunRecordObservation.observed_data if run_id else ExtractedRecord.data
            conditions.append(cast(values, Text).icontains(search, autoescape=True))
        if job_id is not None:
            conditions.append(ExtractedRecord.job_id == job_id)
        if run_id is not None:
            conditions.append(RunRecordObservation.run_id == run_id)
        if content_hash is not None:
            conditions.append(ExtractedRecord.content_hash == content_hash)
        if seen_after is not None:
            conditions.append(ExtractedRecord.last_seen_at >= seen_after)
        if conditions:
            statement = statement.where(*conditions)
            count_statement = count_statement.where(*conditions)
        columns = {
            "first_seen_at": ExtractedRecord.first_seen_at,
            "last_seen_at": ExtractedRecord.last_seen_at,
            "source_url": ExtractedRecord.source_url,
        }
        column = columns[sort]
        statement = statement.order_by(
            column.asc() if order == "asc" else column.desc(), ExtractedRecord.id
        )
        limit = limit_override or page_size
        statement = statement.offset((page - 1) * page_size).limit(limit)
        if run_id is None:
            items: list[ExtractedRecord | RecordSnapshot] = list(
                (await self._session.scalars(statement)).all()
            )
        else:
            items = [
                RecordSnapshot(
                    id=record.id,
                    job_id=record.job_id,
                    first_seen_run_id=record.first_seen_run_id,
                    last_seen_run_id=record.last_seen_run_id,
                    source_url=observation.source_url,
                    canonical_source_url=record.canonical_source_url,
                    record_key=record.record_key,
                    content_hash=observation.content_hash,
                    data=observation.observed_data,
                    extraction_evidence=observation.extraction_evidence,
                    schema_version=observation.schema_version,
                    first_seen_at=record.first_seen_at,
                    last_seen_at=observation.observed_at,
                )
                for record, observation in (await self._session.execute(statement)).all()
            ]
        return items, int(await self._session.scalar(count_statement) or 0)
