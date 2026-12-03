"""Literal notification templates restricted to approved variables."""

import re
from typing import Any
from urllib.parse import urlsplit

from crawlmind.jobs.errors import JobConfigurationError

VARIABLE = re.compile(r"\{\{\s*([a-z_.]+)\s*\}\}")
AVAILABLE = frozenset(
    {
        "workflow.name",
        "workflow.run_id",
        "job.name",
        "record.title",
        "record.source_url",
        "change.field",
        "change.previous_value",
        "change.current_value",
        "change.percentage",
        "change.detected_at",
    }
)


def public_source_url(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    try:
        url = urlsplit(value)
        if (
            url.scheme in {"https", "http"}
            and url.hostname
            and url.username is None
            and url.password is None
        ):
            return url._replace(query="", fragment="").geturl()
    except ValueError:
        pass
    return ""


def validate_template(template: str) -> None:
    remainder = VARIABLE.sub("", template)
    if "{{" in remainder or "}}" in remainder or set(VARIABLE.findall(template)) - AVAILABLE:
        raise JobConfigurationError("notification template contains an unsupported variable")


def render_template(template: str, values: dict[str, Any]) -> str:
    validate_template(template)

    def replace(match: re.Match[str]) -> str:
        value = values.get(match.group(1))
        return str(value)[:320] if isinstance(value, str | int | float | bool) else ""

    text = VARIABLE.sub(replace, template)
    return "".join(character for character in text if character >= " " or character == "\n")[:1800]
