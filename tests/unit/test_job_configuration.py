import pytest
from pydantic import ValidationError

from crawlmind.config import Settings
from crawlmind.jobs.errors import JobConfigurationError
from crawlmind.jobs.schemas import JobCreate, JobExecutionConfiguration
from crawlmind.jobs.service import JobService, version_payload
from crawlmind.scraping.models import ExtractionField, ExtractionSchema
from crawlmind.scraping.security import UrlSafetyPolicy


def payload(**configuration: object) -> JobCreate:
    return JobCreate(
        name="Catalog",
        target_url="https://example.com/catalog",
        configuration=JobExecutionConfiguration(**configuration),
        extraction_schema=ExtractionSchema(fields=[ExtractionField(name="title", selector="h1")]),
    )


def test_identity_fields_must_exist_in_extraction_schema() -> None:
    with pytest.raises(ValidationError, match="unknown extraction fields"):
        payload(identity_fields=["missing"])


def test_version_hash_is_stable_and_includes_target() -> None:
    created = payload(identity_fields=["title"])
    first = version_payload(
        str(created.target_url), created.configuration, created.extraction_schema
    )
    second = version_payload(
        str(created.target_url), created.configuration, created.extraction_schema
    )
    changed = version_payload(
        "https://example.com/other", created.configuration, created.extraction_schema
    )

    assert first[2] == second[2]
    assert first[2] != changed[2]


async def test_job_cannot_exceed_global_rate_limit() -> None:
    service = JobService(
        None,  # type: ignore[arg-type]
        Settings(default_requests_per_second=1),
        UrlSafetyPolicy(),
    )

    with pytest.raises(JobConfigurationError, match="request rate"):
        await service._validate_configuration(payload(requests_per_second=2))
