"""Reusable workflow definitions with account-scoped resource bindings."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel

from crawlmind.jobs.errors import ResourceNotFoundError

from .schemas import GraphPublication, TemplateInput


class Template(BaseModel):
    id: str
    name: str
    description: str
    scheduled: bool = False
    uses_notifications: bool = False
    requires_hybrid: bool = False


TEMPLATES = {
    template.id: template
    for template in (
        Template(
            id="price-monitor",
            name="E-commerce price monitor",
            description="Check product prices and notify when a price drops by at least 10%.",
            scheduled=True,
            uses_notifications=True,
        ),
        Template(
            id="job-listings",
            name="Job listing monitor",
            description="Check an authorized career page and collect new listings with titles.",
            scheduled=True,
            uses_notifications=True,
        ),
        Template(
            id="structured-pipeline",
            name="Structured data pipeline",
            description="Validate titles, remove duplicates, normalize whitespace and export CSV.",
        ),
        Template(
            id="hybrid-extraction",
            name="AI-enhanced extraction",
            description="Run a hybrid scraping job and export evidence-grounded rows as JSON.",
            requires_hybrid=True,
        ),
    )
}


def get_template(key: str) -> Template:
    if key not in TEMPLATES:
        raise ResourceNotFoundError("workflow template was not found")
    return TEMPLATES[key]


def instantiate(
    template: Template, binding: TemplateInput, interval_minutes: int
) -> GraphPublication:
    steps: list[tuple[str, str, dict[str, Any]]] = [
        (
            "schedule_trigger",
            "Scheduled check",
            {
                "cron_expression": "0 * * * *" if interval_minutes <= 60 else "0 9 * * *",
            },
        )
        if template.scheduled
        else ("manual_trigger", "Manual start", {}),
        ("scrape_job", "Scrape records", {"job_id": str(binding.job_id)}),
    ]
    branch_index: int | None = None
    notify: dict[str, UUID | str | None] = {
        "channel_id": str(binding.channel_id) if binding.channel_id else None,
        "template": "New listing: {{record.title}}\n{{record.source_url}}",
    }
    if template.id == "price-monitor":
        predicate = {"field": "percentage_change", "operator": "lte", "value": -10}
        steps += [
            ("change_detection", "Compare prices", {"fields": ["price"]}),
            ("filter", "Drops of 10% or more", {"predicate": predicate}),
            (
                "condition",
                "Any price drops?",
                {"predicate": {"field": "count", "operator": "gt", "value": 0}},
            ),
            (
                "notification",
                "Price alert",
                {
                    **notify,
                    "template": "{{record.title}}: {{change.previous_value}} "
                    "to {{change.current_value}} "
                    "({{change.percentage}}%)\n{{record.source_url}}",
                },
            ),
            ("json", "No change report", {}),
        ]
        branch_index = 4
    elif template.id == "job-listings":
        steps += [
            ("transform", "Normalize titles", {"trim": ["title"]}),
            ("change_detection", "Compare listings", {}),
            (
                "filter",
                "New listings",
                {"predicate": {"field": "change_type", "operator": "eq", "value": "added"}},
            ),
            (
                "filter",
                "With a title",
                {"predicate": {"field": "title", "operator": "is_not_null"}},
            ),
            ("notification", "Listing notification", notify),
        ]
    elif template.requires_hybrid:
        steps += [
            (
                "validate",
                "Require extraction evidence",
                {"require_evidence": True, "on_invalid": "drop"},
            ),
            (
                "filter",
                "Rows with titles",
                {"predicate": {"field": "title", "operator": "is_not_null"}},
            ),
            ("json", "Download JSON", {}),
        ]
    else:
        steps += [
            (
                "validate",
                "Require a title",
                {"checks": [{"field": "title", "value_type": "string"}]},
            ),
            ("deduplicate", "Remove exact duplicates", {}),
            ("transform", "Normalize titles", {"trim": ["title"]}),
            ("csv", "Download CSV", {}),
        ]
    nodes = [
        {"id": f"node-{i}", "type": kind, "name": name, "config": config}
        for i, (kind, name, config) in enumerate(steps)
    ]
    second_branch = branch_index + 1 if branch_index is not None else None
    edges = [
        {
            "id": f"edge-{i}",
            "target": f"node-{i + 1}",
            "source": f"node-{i if i != second_branch else branch_index}",
            "branch": None
            if branch_index is None
            else {branch_index: "true", branch_index + 1: "false"}.get(i),
        }
        for i in range(len(nodes) - 1)
    ]
    layout = {
        f"node-{i}": {
            "x": (i if branch_index is None else min(i, branch_index + 1)) * 230,
            "y": 240 if branch_index is not None and i == branch_index + 2 else 80,
        }
        for i in range(len(steps))
    }
    return GraphPublication.model_validate(
        {
            "name": binding.name or template.name,
            "description": template.description,
            "graph": {"nodes": nodes, "edges": edges},
            "layout": layout,
            "enabled": not template.scheduled,
        }
    )
