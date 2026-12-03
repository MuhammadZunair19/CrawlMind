from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest

from crawlmind.config import Settings
from crawlmind.jobs.errors import JobConfigurationError
from crawlmind.workflows.changes import differences, matches_rule
from crawlmind.workflows.graph import prepare
from crawlmind.workflows.message import public_source_url, render_template
from crawlmind.workflows.notifications import DiscordConfig, ProtectedDelivery, WebhookConfig
from crawlmind.workflows.processing import WorkflowFailure, export, process
from crawlmind.workflows.schemas import Graph, NodeConfig, Rule, TemplateInput, WorkflowData
from crawlmind.workflows.templates import TEMPLATES, instantiate

JOB_ID = UUID("9ed1a9d0-a2da-407e-8f01-1d61bbe7710b")


def test_all_templates_are_bounded_and_layout_independent() -> None:
    for template in TEMPLATES.values():
        payload = instantiate(template, TemplateInput(job_id=JOB_ID), 5)
        prepared = prepare(payload.graph, Settings())
        reversed_graph = Graph(nodes=payload.graph.nodes[::-1], edges=payload.graph.edges[::-1])
        assert prepare(reversed_graph, Settings()).hash == prepared.hash
        assert prepared.order[0] == "node-0"
        assert prepared.order[1] == "node-1"
        for edge in payload.graph.edges:
            assert prepared.order.index(edge.source) < prepared.order.index(edge.target)


@pytest.mark.parametrize(
    "fault", ["cycle", "bad_edge", "invalid_config", "limit", "invalid_branch", "missing_trigger"]
)
def test_graph_rejections(fault: str) -> None:
    template = instantiate(TEMPLATES["structured-pipeline"], TemplateInput(job_id=JOB_ID), 5)
    graph = template.graph.model_dump(mode="json")
    settings = Settings()
    if fault == "cycle":
        graph["edges"].append({"id": "cycle", "source": "node-3", "target": "node-2"})
    elif fault == "bad_edge":
        graph["edges"][0]["target"] = "absent"
    elif fault == "invalid_config":
        graph["nodes"][1]["config"] = {"job_id": "unavailable"}
    elif fault == "limit":
        settings = Settings(workflow_max_nodes=3)
    elif fault == "invalid_branch":
        graph["edges"][0]["branch"] = "true"
    else:
        graph["nodes"][0]["type"] = "csv"
    with pytest.raises(JobConfigurationError):
        prepare(Graph.model_validate(graph), settings)


def test_processing_uses_typed_predicates_bounded_math_and_safe_csv() -> None:
    data = WorkflowData(
        kind="records",
        rows=[{"title": " =CMD()", "price": "99.20"}, {"title": " Other ", "price": 0}],
    )
    condition = NodeConfig(
        id="condition",
        type="condition",
        name="Check",
        config={
            "subject": "any_field",
            "predicate": {"field": "price", "operator": "gte", "value": 99.2},
        },
    )
    assert process(condition, data).branch == "true"
    transform = NodeConfig(
        id="transform",
        type="transform",
        name="Transform",
        config={
            "trim": ["title"],
            "calculations": [
                {"field": "price", "output": "sale", "operator": "multiply", "value": 0.5}
            ],
        },
    )
    result = process(transform, data)
    assert result.rows == [
        {"title": "=CMD()", "price": "99.20", "sale": "49.600"},
        {"title": "Other", "price": 0, "sale": "0.0"},
    ]
    csv = NodeConfig(id="csv", type="csv", name="Export")
    assert b"'=CMD()" in export(csv, result.rows, 1000)
    with pytest.raises(WorkflowFailure, match="workflow_output_limit"):
        export(csv, result.rows, 10)


def test_changes_require_compatible_units_and_nonzero_percentage_baseline() -> None:
    before = {"price": "0.30", "currency": "USD", "price_unit": "each"}
    after = {"price": "0.24", "currency": "USD", "price_unit": "each"}
    assert differences(before, after, "price") == (Decimal("-0.06"), Decimal("-20"))
    assert differences({"price": "0"}, {"price": "3"}, "price") == (Decimal("3"), None)
    assert differences(before, {**after, "currency": "EUR"}, "price") == (None, None)
    assert differences(before, {**after, "price_unit": "box"}, "price") == (None, None)
    assert differences(before, {"price": "invalid"}, "price") == (None, None)
    rule = Rule(field="price", comparison="percentage_decrease", threshold=20)
    assert matches_rule(rule, "modified", "price", before, after)
    assert matches_rule(
        Rule(field="price", comparison="unavailable"), "modified", "price", before, {"price": None}
    )


async def test_outbound_policy_blocks_private_hosts_redirects_and_unknown_outcomes() -> None:
    settings = Settings(notification_allowed_hosts="127.0.0.1")
    production = ProtectedDelivery(settings)
    assert (
        await production.send(WebhookConfig(url="https://127.0.0.1/"), "test", uuid4())
    ).code == "destination_blocked"
    assert (
        await production.send(WebhookConfig(url="http://127.0.0.1/"), "test", uuid4())
    ).code == "destination_blocked"
    request_count = 0

    def redirect(request: httpx.Request) -> httpx.Response:
        nonlocal request_count
        request_count += 1
        assert request.headers["host"] == "127.0.0.1"
        return httpx.Response(307, headers={"Location": "http://169.254.169.254/"})

    provider = ProtectedDelivery.for_tests(settings, transport=httpx.MockTransport(redirect))
    outcome = await provider.send(WebhookConfig(url="http://127.0.0.1/"), "test", uuid4())
    assert outcome.status == "failed"
    assert request_count == 1

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("fixture timeout", request=request)

    provider = ProtectedDelivery.for_tests(settings, transport=httpx.MockTransport(timeout))
    outcome = await provider.send(WebhookConfig(url="http://127.0.0.1/"), "test", uuid4())
    assert outcome.status == "outcome_unknown"
    with pytest.raises(ValueError):
        DiscordConfig(
            webhook_url="https://attacker.example/api/webhooks/1234567890/ABCDEFGHIJKLMNOPQRST"
        )


def test_templates_resolve_literal_values_and_reject_unapproved_paths() -> None:
    assert (
        render_template("Price {{ change.current_value }}", {"change.current_value": 9})
        == "Price 9"
    )
    with pytest.raises(JobConfigurationError):
        render_template("{{env.secret}}", {})
    assert public_source_url("https://example.com/catalog?secret=value#private") == (
        "https://example.com/catalog"
    )
    assert public_source_url("https://user:private@example.com/catalog") == ""
    assert public_source_url("javascript:alert(1)") == ""
