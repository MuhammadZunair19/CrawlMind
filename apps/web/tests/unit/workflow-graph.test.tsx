import { describe, expect, it } from "vitest";
import { validConnection, type Definition, type Graph } from "@/features/workflows/graph";

const definitions: Definition[] = [
  { type: "manual_trigger", label: "Start", inputs: [], output: "trigger", handles: ["output"] },
  { type: "scrape_job", label: "Scrape", inputs: ["trigger"], output: "records", handles: ["output"] },
  { type: "condition", label: "Check", inputs: ["records"], output: null, handles: ["true", "false"] },
  { type: "validate", label: "Validate", inputs: ["records"], output: "records", handles: ["output"] },
  { type: "csv", label: "Export", inputs: ["records"], output: "artifact", handles: [] },
].map((value) => ({ category: "Test", config_schema: {}, capabilities: [], maximum_attempts: 3, maximum_timeout_seconds: 300, ...value })) as Definition[];

const graph: Graph = {
  nodes: definitions.map((definition) => ({ id: definition.type, type: definition.type, name: definition.label, attempts: 2, config: {} })),
  edges: [
    { id: "edge-1", source: "manual_trigger", target: "scrape_job" },
    { id: "edge-2", source: "scrape_job", target: "condition" },
    { id: "edge-3", source: "condition", target: "validate", branch: "true" },
  ],
};

function canConnect(source: string, target: string, sourceHandle = "output") {
  return validConnection({ source, target, sourceHandle, targetHandle: null }, graph, definitions);
}

describe("workflow canvas edges", () => {
  it("accepts compatible outputs and explicit condition handles", () => {
    expect(canConnect("condition", "csv", "false")).toBe(true);
    expect(canConnect("validate", "csv")).toBe(true);
  });

  it("rejects duplicate edges, cycles, terminal outputs, unknown handles, and trigger inputs", () => {
    expect(canConnect("condition", "validate", "true")).toBe(false);
    expect(canConnect("validate", "condition")).toBe(false);
    expect(canConnect("csv", "validate")).toBe(false);
    expect(canConnect("condition", "csv")).toBe(false);
    expect(canConnect("validate", "manual_trigger")).toBe(false);
    expect(canConnect("manual_trigger", "csv")).toBe(false);
    expect(canConnect("unknown", "csv")).toBe(false);
  });
});
