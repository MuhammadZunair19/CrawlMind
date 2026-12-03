"""Registry and deterministic validation of published workflow graphs."""

from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from crawlmind.config import Settings
from crawlmind.jobs.errors import JobConfigurationError
from crawlmind.records.normalization import content_fingerprint
from crawlmind.scheduling.schemas import next_cron_time

from .schemas import (
    AggregateConfig,
    ChangeConfig,
    ConditionConfig,
    DataKind,
    DedupConfig,
    Edge,
    ExportConfig,
    FilterConfig,
    Graph,
    ManualConfig,
    NodeConfig,
    NodeType,
    NotifyConfig,
    ScheduleConfig,
    ScrapeConfig,
    TransformConfig,
    ValidateConfig,
)


@dataclass(frozen=True, slots=True)
class Definition:
    label: str
    category: str
    config: type[BaseModel]
    inputs: tuple[DataKind, ...]
    output: DataKind | None
    capabilities: tuple[str, ...] = ()


RECORDS: tuple[DataKind, ...] = ("records",)
DATA: tuple[DataKind, ...] = ("records", "changes")
REGISTRY: dict[NodeType, Definition] = {
    "manual_trigger": Definition("Manual trigger", "Triggers", ManualConfig, (), "trigger"),
    "schedule_trigger": Definition("Schedule trigger", "Triggers", ScheduleConfig, (), "trigger"),
    "scrape_job": Definition(
        "Scrape job", "Scraping", ScrapeConfig, ("trigger",), "records", ("owned_job",)
    ),
    "filter": Definition("Filter rows", "Data processing", FilterConfig, DATA, None),
    "transform": Definition(
        "Transform records", "Data processing", TransformConfig, RECORDS, "records"
    ),
    "validate": Definition(
        "Validate records", "Data processing", ValidateConfig, RECORDS, "records"
    ),
    "deduplicate": Definition("Deduplicate", "Data processing", DedupConfig, RECORDS, "records"),
    "aggregate": Definition("Aggregate", "Data processing", AggregateConfig, RECORDS, "records"),
    "condition": Definition("Condition", "Logic", ConditionConfig, DATA, None),
    "change_detection": Definition(
        "Detect changes",
        "Monitoring",
        ChangeConfig,
        RECORDS,
        "changes",
        ("historical_observations",),
    ),
    "notification": Definition(
        "Notify",
        "Notifications",
        NotifyConfig,
        (*DATA, "trigger"),
        "receipt",
        ("optional_channel",),
    ),
    "csv": Definition("CSV output", "Outputs", ExportConfig, DATA, "artifact"),
    "json": Definition("JSON output", "Outputs", ExportConfig, DATA, "artifact"),
}


class NodeDefinition(BaseModel):
    type: NodeType
    label: str
    category: str
    config_schema: dict[str, Any]
    inputs: tuple[DataKind, ...]
    output: DataKind | None
    handles: tuple[str, ...]
    capabilities: tuple[str, ...]
    maximum_attempts: int
    maximum_timeout_seconds: int


def node_definitions(settings: Settings) -> list[NodeDefinition]:
    return [
        NodeDefinition(
            type=kind,
            label=value.label,
            category=value.category,
            config_schema=value.config.model_json_schema(),
            inputs=value.inputs,
            output=value.output,
            handles=("true", "false") if kind == "condition" else ("output",),
            capabilities=value.capabilities,
            maximum_attempts=settings.workflow_max_attempts,
            maximum_timeout_seconds=settings.workflow_node_timeout_seconds,
        )
        for kind, value in REGISTRY.items()
    ]


@dataclass(slots=True)
class PreparedGraph:
    graph: Graph
    nodes: dict[str, NodeConfig]
    incoming: dict[str, list[Edge]]
    outgoing: dict[str, list[Edge]]
    order: list[str]
    trigger: str
    hash: str


def prepare(graph: Graph, settings: Settings) -> PreparedGraph:
    if (
        len(graph.nodes) > settings.workflow_max_nodes
        or len(graph.edges) > settings.workflow_max_edges
    ):
        raise JobConfigurationError("workflow exceeds its node or edge limit")
    nodes: dict[str, NodeConfig] = {}
    incoming: dict[str, list[Edge]] = defaultdict(list)
    outgoing: dict[str, list[Edge]] = defaultdict(list)
    for node in graph.nodes:
        if node.id in nodes:
            raise JobConfigurationError("workflow node identifiers must be unique")
        if node.attempts > settings.workflow_max_attempts or (
            node.timeout_seconds and node.timeout_seconds > settings.workflow_node_timeout_seconds
        ):
            raise JobConfigurationError(f"node {node.id} exceeds its retry or timeout limit")
        try:
            config = REGISTRY[node.type].config.model_validate(node.config)
        except ValidationError as exc:
            field = ".".join(str(part) for part in exc.errors()[0]["loc"])
            raise JobConfigurationError(
                f"invalid configuration for node {node.id} ({field or 'config'})"
            ) from exc
        if isinstance(config, ScheduleConfig):
            now = datetime.now(UTC)
            try:
                first = next_cron_time(config.cron_expression, config.timezone, now)
                second = next_cron_time(config.cron_expression, config.timezone, first)
            except ValueError as exc:
                raise JobConfigurationError("workflow schedule has no valid occurrence") from exc
            if (second - first).total_seconds() < settings.workflow_schedule_minimum_seconds:
                raise JobConfigurationError("workflow schedule is more frequent than allowed")
        nodes[node.id] = node.model_copy(update={"config": config.model_dump(mode="json")})
    triggers = [key for key, node in nodes.items() if not REGISTRY[node.type].inputs]
    if len(triggers) != 1:
        raise JobConfigurationError("workflow requires exactly one trigger")
    ids, pairs = set(), set()
    for edge in graph.edges:
        connection = (edge.source, edge.target, edge.branch)
        if edge.id in ids or connection in pairs:
            raise JobConfigurationError("workflow edge identifiers and connections must be unique")
        ids.add(edge.id)
        pairs.add(connection)
        if edge.source not in nodes or edge.target not in nodes or edge.source == edge.target:
            raise JobConfigurationError("workflow edge references invalid nodes")
        if (nodes[edge.source].type == "condition") != (edge.branch is not None):
            raise JobConfigurationError("only condition edges use true or false handles")
        incoming[edge.target].append(edge)
        outgoing[edge.source].append(edge)
    if incoming[triggers[0]] or any(not incoming[key] for key in nodes if key != triggers[0]):
        raise JobConfigurationError("every execution node must connect to the trigger")
    counts = {key: len(incoming[key]) for key in nodes}
    remaining = deque(triggers)
    order: list[str] = []
    outputs: dict[str, DataKind] = {}
    depths: dict[str, int] = {}
    while remaining:
        key = remaining.popleft()
        node = nodes[key]
        spec = REGISTRY[node.type]
        upstream = [outputs[edge.source] for edge in incoming[key]]
        if (
            any(kind not in spec.inputs for kind in upstream)
            or len(set(upstream)) > 1
            or (spec.output in {"receipt", "artifact"} and outgoing[key])
            or (node.type in {"scrape_job", "change_detection"} and len(upstream) != 1)
            or (node.type == "condition" and not outgoing[key])
        ):
            raise JobConfigurationError(f"incompatible connections at node {key}")
        depths[key] = 1 + max((depths[edge.source] for edge in incoming[key]), default=0)
        if depths[key] > settings.workflow_max_depth:
            raise JobConfigurationError("workflow exceeds its depth limit")
        outputs[key] = spec.output or upstream[0]
        order.append(key)
        for edge in sorted(outgoing[key], key=lambda item: item.id):
            counts[edge.target] -= 1
            if counts[edge.target] == 0:
                remaining.append(edge.target)
    if len(order) != len(nodes):
        raise JobConfigurationError("workflow contains a cycle or an unreachable branch")
    canonical = Graph(
        nodes=sorted(nodes.values(), key=lambda node: node.id),
        edges=sorted(graph.edges, key=lambda edge: edge.id),
    )
    return PreparedGraph(
        canonical,
        nodes,
        dict(incoming),
        dict(outgoing),
        order,
        triggers[0],
        content_fingerprint(canonical.model_dump(mode="json")),
    )
