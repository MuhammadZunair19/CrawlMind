"""Reproduce the bounded workflow validation microbenchmark."""

import json
import os
import platform
from statistics import median, quantiles
from time import perf_counter
from uuid import UUID

from crawlmind.config import Settings
from crawlmind.workflows.graph import prepare
from crawlmind.workflows.schemas import Graph


def large_graph() -> Graph:
    nodes = [
        {"id": "start", "type": "manual_trigger", "name": "Start"},
        {
            "id": "scrape",
            "type": "scrape_job",
            "name": "Scrape",
            "config": {"job_id": str(UUID(int=1))},
        },
    ]
    nodes.extend(
        {"id": f"transform-{index}", "type": "transform", "name": f"Transform {index}"}
        for index in range(30)
    )
    edges = [{"id": "edge-start", "source": "start", "target": "scrape"}]
    edges.extend(
        {"id": f"edge-input-{index}", "source": "scrape", "target": f"transform-{index}"}
        for index in range(30)
    )
    pairs = [(source, target) for source in range(10) for target in range(10, 30)]
    edges.extend(
        {
            "id": f"edge-{source}-{target}",
            "source": f"transform-{source}",
            "target": f"transform-{target}",
        }
        for source, target in pairs[:49]
    )
    return Graph.model_validate({"nodes": nodes, "edges": edges})


def main() -> None:
    graph = large_graph()
    settings = Settings()
    prepare(graph, settings)
    durations = []
    for _ in range(250):
        before = perf_counter()
        prepare(graph, settings)
        durations.append((perf_counter() - before) * 1000)
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "processor": platform.processor(),
                "logical_cpus": os.cpu_count(),
                "python": platform.python_version(),
                "nodes": len(graph.nodes),
                "edges": len(graph.edges),
                "runs": len(durations),
                "median_ms": round(median(durations), 3),
                "p95_ms": round(quantiles(durations, n=20)[18], 3),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
