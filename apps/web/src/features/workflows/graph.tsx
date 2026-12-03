"use client";

import {
  Background, BackgroundVariant, Controls, Handle, MiniMap, Position, ReactFlow,
  type Connection, type Edge, type Node, type NodeProps, type OnNodesChange, type ReactFlowProps,
} from "@xyflow/react";
import {
  Bell, Braces, CalendarClock, DatabaseZap, FileSpreadsheet, GitBranch, ListFilter,
  Network, Play, ScanSearch, ShieldCheck, Sigma, Sparkles, Workflow,
} from "lucide-react";
import { useState } from "react";
import { Status } from "@/components/ui";
import type { Schema } from "@/lib/api";

export type Graph = Schema<"Graph-Output">;
export type Layout = Record<string, Schema<"Position">>;
export type Step = Schema<"NodeConfig">;
export type Definition = Schema<"NodeDefinition">;
type CanvasNode = Node<{ step: Step; state?: string }, "step">;

export const icons = {
  manual_trigger: Play, schedule_trigger: CalendarClock, scrape_job: DatabaseZap,
  filter: ListFilter, transform: Sparkles, validate: ShieldCheck, deduplicate: Network,
  aggregate: Sigma, condition: GitBranch, change_detection: ScanSearch, notification: Bell,
  csv: FileSpreadsheet, json: Braces,
};

function StepCard({ data, selected }: NodeProps<CanvasNode>) {
  const { step, state } = data;
  const Icon = icons[step.type] ?? Workflow;
  const isTrigger = step.type === "manual_trigger" || step.type === "schedule_trigger";
  const isOutput = ["notification", "csv", "json"].includes(step.type);
  return <div className="workflow-node" data-selected={selected} data-state={state}>
    {!isTrigger && <Handle type="target" position={Position.Left} aria-label="Input" />}
    <div className="workflow-node-icon"><Icon size={18} aria-hidden="true" /></div>
    <div className="workflow-node-label"><strong>{step.name || "Unnamed node"}</strong><span>{step.type.replaceAll("_", " ")}</span></div>
    {state && <Status value={state} />}
    {step.type === "condition" ? <div className="workflow-branches">
      <span>True</span><Handle id="true" type="source" position={Position.Right} style={{ top: "34%" }} aria-label="True branch" />
      <span>False</span><Handle id="false" type="source" position={Position.Right} style={{ top: "73%" }} aria-label="False branch" />
    </div> : !isOutput && <Handle id="output" type="source" position={Position.Right} aria-label="Output" />}
  </div>;
}

const nodeTypes = { step: StepCard };

function defaultPositions(graph: Graph): Layout {
  const levels = new Map<string, number>();
  for (let pass = 0; pass < graph.nodes.length; pass++) {
    let updated = false;
    for (const edge of graph.edges ?? []) {
      const next = (levels.get(edge.source) ?? 0) + 1;
      if (next > (levels.get(edge.target) ?? 0)) {
        levels.set(edge.target, next);
        updated = true;
      }
    }
    if (!updated) break;
  }
  const rows = new Map<number, number>();
  return Object.fromEntries(graph.nodes.map((node) => {
    const level = levels.get(node.id) ?? 0;
    const row = rows.get(level) ?? 0;
    rows.set(level, row + 1);
    return [node.id, { x: level * 245 + 40, y: row * 150 + 70 }];
  }));
}

export function validConnection(connection: Connection | Edge, graph: Graph, definitions: Definition[]) {
  const { source, target, sourceHandle } = connection;
  const from = graph.nodes.find((node) => node.id === source);
  const to = graph.nodes.find((node) => node.id === target);
  if (!from || !to || source === target) return false;
  const origin = definitions.find((item) => item.type === from.type);
  const destination = definitions.find((item) => item.type === to.type);
  if (!origin || !destination?.inputs.length || !origin.handles.includes(sourceHandle ?? "output")) return false;
  if (origin.output && !destination.inputs.includes(origin.output)) return false;
  const edges = graph.edges ?? [];
  if (edges.some((edge) => edge.source === source && edge.target === target && (edge.branch ?? "output") === sourceHandle)) return false;
  const frontier = [target];
  const visited = new Set<string>();
  while (frontier.length) {
    const id = frontier.pop();
    if (id === source) return false;
    if (id && !visited.has(id)) {
      visited.add(id);
      frontier.push(...edges.filter((edge) => edge.source === id).map((edge) => edge.target));
    }
  }
  return true;
}

export function GraphCanvas({
  graph, layout, selected, selectedEdge, states, editable = false, ...props
}: {
  graph: Graph; layout?: Layout; selected?: string; selectedEdge?: string; states?: Map<string, string>; editable?: boolean;
} & Pick<ReactFlowProps<CanvasNode, Edge>, "onNodeClick" | "onPaneClick" | "onNodeDrag" | "onNodeDragStop" | "onEdgeClick" | "onConnect" | "isValidConnection" | "onDrop" | "onDragOver">) {
  const [measurements, setMeasurements] = useState<Record<string, NonNullable<CanvasNode["measured"]>>>({});
  const fallback = defaultPositions(graph);
  const nodes: CanvasNode[] = graph.nodes.map((step) => ({
    id: step.id, type: "step", position: layout?.[step.id] ?? fallback[step.id],
    data: { step, state: states?.get(step.id) }, selected: step.id === selected,
    ariaLabel: step.name, measured: measurements[step.id],
  }));
  const edges: Edge[] = (graph.edges ?? []).map((edge) => ({
    id: edge.id, source: edge.source, target: edge.target, sourceHandle: edge.branch ?? "output",
    label: edge.branch === "true" ? "True" : edge.branch === "false" ? "False" : undefined,
    selected: selectedEdge === edge.id, type: "smoothstep",
  }));
  const onNodesChange: OnNodesChange<CanvasNode> = (changes) => {
    // The minimap reads measurements from the controlled nodes.
    const measured = changes.filter((change) => change.type === "dimensions");
    if (!measured.length) return;
    setMeasurements((previous) => {
      const next = { ...previous };
      let updated = false;
      for (const { id, dimensions } of measured) {
        if (!dimensions) continue;
        if (previous[id]?.width === dimensions.width && previous[id]?.height === dimensions.height) continue;
        next[id] = dimensions;
        updated = true;
      }
      return updated ? next : previous;
    });
  };
  return <div className="workflow-canvas" aria-label="Workflow graph">
    <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} fitView fitViewOptions={{ maxZoom: 1, padding: 0.22 }}
      minZoom={0.1} maxZoom={2} nodesDraggable={editable} nodesConnectable={editable}
      deleteKeyCode={null} onNodesChange={onNodesChange} onlyRenderVisibleElements={false} proOptions={{ hideAttribution: true }}
      {...props}>
      <Background variant={BackgroundVariant.Dots} color="var(--border)" gap={19} size={1.3} />
      <Controls showInteractive={false} />
      <MiniMap pannable zoomable ariaLabel="Graph minimap" className="workflow-map"
        style={{ width: 132, height: 84 }} nodeColor="var(--accent)"
        bgColor="var(--panel)" maskColor="color-mix(in srgb, var(--bg) 62%, transparent)" />
    </ReactFlow>
  </div>;
}
