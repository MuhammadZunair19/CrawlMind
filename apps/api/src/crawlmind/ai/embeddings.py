"""Offline embeddings and same-job exact cosine suggestions."""

import asyncio
import importlib
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from threading import Lock
from typing import Protocol, cast
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from crawlmind.ai.provider import AIError
from crawlmind.config import Settings
from crawlmind.database.models import ExtractedRecord, RecordEmbedding, utc_now
from crawlmind.records.normalization import canonical_json, content_fingerprint


class EmbeddingProvider(Protocol):
    async def encode(self, texts: list[str]) -> list[list[float]]: ...


class _Array(Protocol):
    def tolist(self) -> list[list[float]]: ...


class _Model(Protocol):
    def encode(
        self,
        texts: list[str],
        *,
        batch_size: int,
        normalize_embeddings: bool,
        show_progress_bar: bool,
    ) -> _Array: ...


@lru_cache(maxsize=1)
def _local_model(directory: str, revision: str, device: str) -> _Model:
    if not Path(directory).is_dir():
        raise AIError("embedding_model_unavailable", "Local embedding snapshot is unavailable")
    try:
        library = importlib.import_module("sentence_transformers")
        model = library.SentenceTransformer(
            directory,
            device=device,
            local_files_only=True,
            trust_remote_code=False,
            model_kwargs={"use_safetensors": True},
        )
    except Exception as exc:
        raise AIError(
            "embedding_model_unavailable", "Local embedding model could not load"
        ) from exc
    return cast(_Model, model)


_model_lock = Lock()


def validate_vector(vector: list[float], dimensions: int) -> list[float]:
    if len(vector) != dimensions or not all(math.isfinite(v) for v in vector):
        raise AIError("embedding_invalid", "Embedding has invalid dimensions or values")
    magnitude = math.hypot(*vector)
    if magnitude == 0 or not math.isfinite(magnitude):
        raise AIError("embedding_invalid", "Embedding is not a valid nonzero vector")
    return [v / magnitude for v in vector]


class LocalEmbeddings:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def encode(self, texts: list[str]) -> list[list[float]]:
        settings = self.settings
        if not settings.embeddings_enabled or settings.embedding_model_directory is None:
            raise AIError("embeddings_disabled", "Local embeddings are disabled")
        if not 1 <= len(texts) <= settings.embedding_batch_size:
            raise AIError("embedding_invalid", "Embedding batch exceeds its limit")
        if any(not text or len(text) > settings.embedding_max_chars for text in texts):
            raise AIError("embedding_invalid", "Embedding input exceeds its length limit")

        def compute() -> list[list[float]]:
            with _model_lock:
                model = _local_model(
                    settings.embedding_model_directory or "",
                    settings.embedding_model_version,
                    settings.embedding_device,
                )
                try:
                    return model.encode(
                        texts,
                        batch_size=settings.embedding_batch_size,
                        normalize_embeddings=True,
                        show_progress_bar=False,
                    ).tolist()
                except Exception as exc:
                    raise AIError("embedding_failed", "Local embedding inference failed") from exc

        work = asyncio.create_task(asyncio.to_thread(compute))
        try:
            vectors = await asyncio.shield(work)
        except asyncio.CancelledError:
            # Keep the distributed slot until native compute exits or Celery kills the process.
            await asyncio.gather(work, return_exceptions=True)
            raise
        if len(vectors) != len(texts):
            raise AIError("embedding_invalid", "Embedding model returned an invalid batch")
        return [validate_vector(vector, settings.embedding_dimensions) for vector in vectors]


@dataclass(frozen=True)
class PreparedEmbedding:
    record_id: UUID
    content_hash: str
    fields: list[str]
    vector: list[float]


async def prepare_embedding(
    record: ExtractedRecord, fields: list[str], provider: EmbeddingProvider
) -> PreparedEmbedding:
    if any(field not in record.data for field in fields) or all(
        record.data[field] in (None, "", []) for field in fields
    ):
        raise AIError("embedding_invalid", "Comparison fields require existing record values")
    text = canonical_json({field: record.data[field] for field in fields})
    vectors = await provider.encode([text])
    if len(vectors) != 1:
        raise AIError("embedding_invalid", "Embedding model returned an invalid batch")
    return PreparedEmbedding(record.id, record.content_hash, sorted(fields), vectors[0])


async def store_embedding(
    session: AsyncSession, prepared: PreparedEmbedding, settings: Settings
) -> None:
    record = await session.get(ExtractedRecord, prepared.record_id, with_for_update=True)
    if record is None or record.content_hash != prepared.content_hash:
        raise AIError("embedding_stale", "Record changed during embedding; submit it again")
    statement = insert(RecordEmbedding).values(
        record_id=record.id,
        content_hash=prepared.content_hash,
        model_identifier=settings.embedding_model,
        model_version=settings.embedding_model_version,
        fields=prepared.fields,
        field_key=content_fingerprint({"fields": prepared.fields}),
        embedding_dimensions=settings.embedding_dimensions,
        embedding=validate_vector(prepared.vector, settings.embedding_dimensions),
    )
    await session.execute(
        statement.on_conflict_do_update(
            constraint="uq_embedding_record_model_fields",
            set_={
                "embedding": statement.excluded.embedding,
                "content_hash": statement.excluded.content_hash,
                "embedding_dimensions": statement.excluded.embedding_dimensions,
                "updated_at": utc_now(),
            },
        )
    )


class SimilarRecord(BaseModel):
    record_id: UUID
    similarity: float
    content_hash: str
    source_content_hash: str
    model: str
    model_version: str
    fields: list[str]
    detected_at: str


async def similar_records(
    session: AsyncSession,
    record: ExtractedRecord,
    fields: list[str],
    settings: Settings,
    limit: int,
) -> list[SimilarRecord]:
    if not settings.semantic_dedup_enabled:
        raise AIError("semantic_disabled", "Semantic duplicate suggestions are disabled")
    key = content_fingerprint({"fields": sorted(fields)})
    compatible = (
        RecordEmbedding.model_identifier == settings.embedding_model,
        RecordEmbedding.model_version == settings.embedding_model_version,
        RecordEmbedding.embedding_dimensions == settings.embedding_dimensions,
        RecordEmbedding.field_key == key,
    )
    source = await session.scalar(
        select(RecordEmbedding).where(
            RecordEmbedding.record_id == record.id,
            RecordEmbedding.content_hash == record.content_hash,
            *compatible,
        )
    )
    if source is None:
        raise AIError("embedding_unavailable", "A current embedding is required for these fields")
    similarity = 1 - RecordEmbedding.embedding.cosine_distance(source.embedding)
    statement = (
        select(RecordEmbedding, similarity.label("similarity"))
        .join(ExtractedRecord, ExtractedRecord.id == RecordEmbedding.record_id)
        .where(
            *compatible,
            ExtractedRecord.job_id == record.job_id,
            ExtractedRecord.id != record.id,
            ExtractedRecord.content_hash == RecordEmbedding.content_hash,
            similarity >= settings.semantic_similarity_threshold,
        )
        .order_by(similarity.desc(), RecordEmbedding.record_id)
        .limit(limit)
    )
    return [
        SimilarRecord(
            record_id=match.record_id,
            similarity=max(-1.0, min(1.0, float(score))),
            content_hash=match.content_hash,
            source_content_hash=record.content_hash,
            model=match.model_identifier,
            model_version=match.model_version,
            fields=match.fields,
            detected_at=utc_now().isoformat(),
        )
        for match, score in (await session.execute(statement)).all()
    ]
