"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ReactFlowProvider, useReactFlow } from "@xyflow/react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronRight, CirclePlay, History, Plus, Redo2, Save, Trash2, Undo2 } from "lucide-react";
import { useEffect, useState } from "react";
import { z } from "zod";
import { Button, Empty, Failure, Field, Heading, Popup, Result, useResource, label } from "@/components/ui";
import { ApiError, api, type Schema } from "@/lib/api";
import { GraphCanvas, icons, validConnection, type Definition, type Layout, type Step } from "./graph";

type Draft = Schema<"GraphPublication">;
type Value = Schema<"JsonValue">;
type Config = NonNullable<Step["config"]>;
type Property = { type?: string; default?: Value; const?: Value; enum?: Value[]; description?: string; minimum?: number; maximum?: number; anyOf?: Property[] };

const empty: Draft = {
  name: "Untitled workflow", description: "", enabled: true,
  graph: { nodes: [{ id: "manual-start", name: "Manual start", type: "manual_trigger", attempts: 2, config: {} }], edges: [] },
  layout: { "manual-start": { x: 40, y: 85 } },
};

export function WorkflowEditor({ id }: { id?: string }) {
  const definitions = useResource<Definition[]>("/api/v1/workflow-node-types");
  const workflow = useResource<Schema<"WorkflowDetail">>(`/api/v1/workflows/${id}`, undefined, undefined, !!id);
  return <Result resource={definitions}>{(registry) =>
    <ReactFlowProvider>{id
      ? <Result resource={workflow}>{(data) => <Editor key={id} initial={data} definitions={registry} />}</Result>
      : <Editor definitions={registry} />}
    </ReactFlowProvider>
  }</Result>;
}

function Editor({ initial, definitions }: { initial?: Schema<"WorkflowDetail">; definitions: Definition[] }) {
  const router = useRouter();
  const cache = useQueryClient();
  const flow = useReactFlow();
  const [draft, setDraft] = useState<Draft>(initial ?? empty);
  const [saved, setSaved] = useState<Draft>(initial ?? empty);
  const [revision, setRevision] = useState(initial?.revision);
  const [undo, setUndo] = useState<Draft[]>([]);
  const [redo, setRedo] = useState<Draft[]>([]);
  const [selected, select] = useState<string | undefined>();
  const [selectedEdge, selectEdge] = useState<string | undefined>();
  const [dragged, setDragged] = useState<Layout>({});
  const [invalidInputs, setInvalidInputs] = useState<string[]>([]);
  const [versionHistory, showVersions] = useState(false);
  const [preview, setPreview] = useState<string | null>(null);
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);
  const current = draft.graph.nodes.find((node) => node.id === selected);
  const definition = definitions.find((item) => item.type === current?.type);
  const groups = [...new Set(definitions.map((item) => item.category))];
  const invalid = invalidInputs.length > 0;
  const jobs = useResource<Schema<"JobPage">>("/api/v1/jobs", { page_size: 100 });
  const channels = useResource<Schema<"Channel">[]>("/api/v1/notification-channels", { limit: 100 });
  const versionPath = `/api/v1/workflows/${initial?.id}/versions`;
  const versions = useResource<Schema<"Version">[]>(versionPath, undefined, undefined, !!initial && versionHistory);
  const save = useMutation({
    mutationFn: () => api<Schema<"WorkflowDetail">>(
      initial ? `/api/v1/workflows/${initial.id}` : "/api/v1/workflows",
      { method: initial ? "PATCH" : "POST", body: { ...publication(draft), expected_revision: revision } },
    ),
    onSuccess(value) {
      setSaved(value);
      setDraft(value);
      setRevision(value.revision);
      cache.setQueryData([`/api/v1/workflows/${value.id}`, undefined], value);
      void cache.invalidateQueries({ queryKey: ["/api/v1/workflows"] });
      if (!initial) router.replace(`/workflows/${value.id}/edit`);
    },
  });
  const validate = useMutation({
    mutationFn: () => api<Schema<"Validation">>("/api/v1/workflows/validate", {
      method: "POST", body: publication(draft),
    }),
  });
  const execute = useMutation({
    mutationFn: () => api<Schema<"Run">>(`/api/v1/workflows/${initial?.id}/execute`, {
      method: "POST", idempotencyKey: crypto.randomUUID(),
    }),
    onSuccess(value) { router.push(`/workflow-runs/${value.id}`); },
  });
  const restore = useMutation({
    mutationFn: (version: number) => api<Schema<"WorkflowDetail">>(`${versionPath}/${version}/restore`, {
      method: "POST", body: { expected_revision: revision },
    }),
    onSuccess(value) {
      setDraft(value); setSaved(value); setRevision(value.revision); setUndo([]); setRedo([]);
      cache.setQueryData([`/api/v1/workflows/${value.id}`, undefined], value);
      void cache.invalidateQueries({ queryKey: [versionPath] });
    },
  });

  useEffect(() => {
    if (!dirty && !invalid) return;
    const unload = (event: BeforeUnloadEvent) => { event.preventDefault(); };
    const click = (event: MouseEvent) => {
      const target = event.target instanceof Element ? event.target.closest("a[href]") : null;
      if (target instanceof HTMLAnchorElement && target.href !== location.href && !window.confirm("Leave without saving this workflow?")) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    window.addEventListener("beforeunload", unload);
    document.addEventListener("click", click, true);
    return () => { window.removeEventListener("beforeunload", unload); document.removeEventListener("click", click, true); };
  }, [dirty, invalid]);

  function update(next: Draft) {
    if (JSON.stringify(draft) === JSON.stringify(next)) return;
    setUndo((history) => [...history.slice(-39), draft]);
    setRedo([]);
    setDraft(next);
    validate.reset();
    save.reset();
    execute.reset();
  }

  function insert(item: Definition, position?: { x: number; y: number }) {
    const id = `step-${crypto.randomUUID()}`;
    const properties = (item.config_schema.properties ?? {}) as Record<string, Property>;
    const config = Object.fromEntries(Object.entries(properties).filter(([, value]) => value.default !== undefined)
      .map(([key, value]) => [key, value.default as Value]));
    if (item.type === "schedule_trigger") config.cron_expression = "0 * * * *";
    if (item.type === "scrape_job" && jobs.data?.items[0]) config.job_id = jobs.data.items[0].id;
    if (item.type === "condition" || item.type === "filter") config.predicate = { field: item.type === "condition" ? "count" : "title", operator: item.type === "condition" ? "gt" : "is_not_null", value: item.type === "condition" ? 0 : null };
    const existingTrigger = draft.graph.nodes.find((node) => node.type.endsWith("_trigger"));
    const step: Step = { id, type: item.type, name: item.label, config, attempts: Math.min(2, item.maximum_attempts) };
    const layout = { ...draft.layout };
    if (!item.inputs.length && existingTrigger) {
      // Replacing the trigger preserves its position and outgoing connections.
      const replacement = { ...step, id: existingTrigger.id };
      update({ ...draft, graph: { ...draft.graph, nodes: draft.graph.nodes.map((node) => node.id === replacement.id ? replacement : node) } });
      select(replacement.id);
    } else {
      layout[id] = position ?? { x: 80 + (draft.graph.nodes.length % 4) * 230, y: 120 + Math.floor(draft.graph.nodes.length / 4) * 110 };
      update({ ...draft, graph: { ...draft.graph, nodes: [...draft.graph.nodes, step] }, layout });
      select(id);
    }
    selectEdge(undefined);
  }

  function changeStep(step: Step) {
    update({ ...draft, graph: { ...draft.graph, nodes: draft.graph.nodes.map((node) => node.id === step.id ? step : node) } });
  }

  function remove() {
    const edges = (draft.graph.edges ?? []).filter((edge) => selectedEdge ? edge.id !== selectedEdge : edge.source !== selected && edge.target !== selected);
    const nodes = selectedEdge ? draft.graph.nodes : draft.graph.nodes.filter((node) => node.id !== selected);
    const layout = Object.fromEntries(Object.entries(draft.layout ?? {}).filter(([id]) => nodes.some((node) => node.id === id)));
    update({ ...draft, graph: { nodes, edges }, layout });
    if (selected) setInvalidInputs((items) => items.filter((key) => !key.startsWith(`${selected}:`)));
    select(undefined);
    selectEdge(undefined);
  }

  function stepHistory(back: boolean) {
    const items = back ? undo : redo;
    const previous = items.at(-1);
    if (!previous) return;
    setDraft(previous); setInvalidInputs([]); setPreview(null); validate.reset(); save.reset();
    if (back) { setUndo(items.slice(0, -1)); setRedo([...redo, draft]); }
    else { setRedo(items.slice(0, -1)); setUndo([...undo, draft]); }
  }

  const error = save.error || validate.error || execute.error;
  return <>
    <Heading title={initial ? "Edit workflow" : "New workflow"} description="Connect typed steps and publish a version you can run." actions={
      <Link href={initial ? `/workflows/${initial.id}` : "/workflows"} className="button button-secondary">Back to {initial ? "workflow" : "workflows"}</Link>
    } />
    <div className="workflow-editor panel">
      <div className="workflow-toolbar">
        <div className="workflow-title">
          <input aria-label="Workflow name" value={draft.name} maxLength={200} onChange={(event) => update({ ...draft, name: event.target.value })} />
          <span className="pill">{dirty || invalid ? "Unsaved changes" : revision ? `Revision ${revision}` : "Draft"}</span>
        </div>
        <div className="actions">
          <Button variant="ghost" aria-label="Undo" disabled={!undo.length} onClick={() => stepHistory(true)}><Undo2 size={16} /></Button>
          <Button variant="ghost" aria-label="Redo" disabled={!redo.length} onClick={() => stepHistory(false)}><Redo2 size={16} /></Button>
          {initial && <Button variant="secondary" onClick={() => showVersions(true)}><History size={16} /> Versions</Button>}
          <Button variant="secondary" disabled={invalid || validate.isPending} onClick={() => validate.mutate()}><Check size={16} /> Validate</Button>
          {initial && <Button variant="secondary" disabled={dirty || invalid || !draft.enabled || execute.isPending} onClick={() => execute.mutate()}><CirclePlay size={16} /> Execute</Button>}
          <Button disabled={invalid || save.isPending || (!!initial && !dirty) || initial?.archived_at != null} onClick={() => save.mutate()}><Save size={16} /> Save workflow</Button>
        </div>
      </div>
      {error && <div className="workflow-feedback"><Failure error={error} />{error instanceof ApiError && error.status === 409 && <p>Reload the published version before saving again. Your draft is still here.</p>}</div>}
      {validate.data && <p className="workflow-feedback workflow-valid" role="status">Graph valid · {validate.data.execution_order.length} steps</p>}
      <div className="workflow-editor-grid">
        <aside className="workflow-library" aria-label="Node library">
          <h2>Node library</h2>
          {groups.map((group) => <div className="workflow-group" key={group}><h3>{group}</h3>
            {definitions.filter((item) => item.category === group).map((item) => {
              const Icon = icons[item.type];
              return <button type="button" key={item.type} onClick={() => insert(item)} draggable
                onDragStart={(event) => { event.dataTransfer.setData("application/crawlmind-node", item.type); event.dataTransfer.effectAllowed = "copy"; }}>
                <Icon size={17} /><span>{item.label}</span><Plus size={13} />
              </button>;
            })}
          </div>)}
        </aside>
        <GraphCanvas graph={draft.graph} layout={{ ...draft.layout, ...dragged }} selected={selected} selectedEdge={selectedEdge} editable
          onNodeClick={(_, node) => { select(node.id); selectEdge(undefined); setPreview(null); }}
          onEdgeClick={(_, edge) => { select(undefined); selectEdge(edge.id); }}
          onPaneClick={() => { select(undefined); selectEdge(undefined); }}
          onNodeDrag={(_, node) => setDragged({ [node.id]: node.position })}
          onNodeDragStop={(_, node) => { setDragged({}); update({ ...draft, layout: { ...draft.layout, [node.id]: node.position } }); }}
          onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; }}
          onDrop={(event) => {
            event.preventDefault();
            const item = definitions.find((entry) => entry.type === event.dataTransfer.getData("application/crawlmind-node"));
            if (item) insert(item, flow.screenToFlowPosition({ x: event.clientX, y: event.clientY }));
          }}
          isValidConnection={(connection) => validConnection(connection, draft.graph, definitions)}
          onConnect={(connection) => {
            if (!validConnection(connection, draft.graph, definitions)) return;
            const branch = connection.sourceHandle === "true" || connection.sourceHandle === "false" ? connection.sourceHandle : null;
            update({ ...draft, graph: { ...draft.graph, edges: [...(draft.graph.edges ?? []), {
              id: `edge-${crypto.randomUUID()}`, source: connection.source, target: connection.target, branch,
            }] } });
          }} />
        <aside className="workflow-inspector" aria-label="Node configuration">
          {current && definition ? <>
            <h2>{definition.label}</h2>
            <Field label="Node name"><input value={current.name} maxLength={200} onChange={(event) => changeStep({ ...current, name: event.target.value })} /></Field>
            <div className="workflow-port"><span>Input</span><strong>{definition.inputs.join(", ") || "Start"}</strong></div>
            <div className="workflow-port"><span>Output</span><strong>{definition.output ?? "Same as input"}</strong></div>
            <ConfigFields key={`${current.id}-${current.type}`} step={current} definition={definition}
              jobs={jobs.data?.items ?? []} channels={channels.data ?? []}
              change={(config) => { changeStep({ ...current, config }); setPreview(null); }}
              invalid={(field, value) => {
                const key = `${current.id}:${field}`;
                setInvalidInputs((items) => value ? [...new Set([...items, key])] : items.filter((item) => item !== key));
              }} />
            {current.type === "notification" && <><Button variant="secondary" onClick={async () => {
              try {
                const value = await api<Schema<"PreviewResult">>("/api/v1/notification-preview", { method: "POST", body: { template: current.config?.template } });
                setPreview(value.message);
              } catch (error) { setPreview(error instanceof Error ? error.message : "Preview unavailable"); }
            }}>Preview notification</Button>{preview && <pre className="workflow-message">{preview}</pre>}</>}
            <details className="workflow-settings"><summary>Execution settings</summary>
              <Field label="Attempts"><input type="number" min={1} max={definition.maximum_attempts} value={current.attempts}
                onChange={(event) => changeStep({ ...current, attempts: Number(event.target.value) })} /></Field>
              <Field label="Timeout in seconds"><input type="number" min={5} max={definition.maximum_timeout_seconds} value={current.timeout_seconds ?? ""}
                placeholder={String(definition.maximum_timeout_seconds)} onChange={(event) => changeStep({ ...current, timeout_seconds: event.target.value ? Number(event.target.value) : null })} /></Field>
            </details>
            <Button variant="ghost" onClick={remove}><Trash2 size={16} /> Remove node</Button>
          </> : selectedEdge ? <>
            <h2>Connection</h2><Button variant="secondary" onClick={remove}><Trash2 size={16} /> Remove connection</Button>
          </> : <>
            <h2>Workflow settings</h2>
            <Field label="Description"><textarea rows={3} value={draft.description} maxLength={2000} onChange={(event) => update({ ...draft, description: event.target.value })} /></Field>
            <label className="workflow-check"><input type="checkbox" checked={draft.enabled} onChange={(event) => update({ ...draft, enabled: event.target.checked })} /> Allow execution</label>
            <p>Select a node to configure it. Connect steps by dragging from an output handle to an input handle.</p>
          </>}
        </aside>
      </div>
    </div>
    {initial && <Popup open={versionHistory} onOpenChange={showVersions} title="Workflow versions">
      {restore.error && <Failure error={restore.error} />}
      <Result resource={versions}>{(items) => items.length ? <div className="linked-list">{items.map((item) =>
        <div className="workflow-version" key={item.id}><strong>Version {item.version_number}</strong><code>{item.graph_hash.slice(0, 12)}</code>
          <Button variant="secondary" disabled={dirty || invalid || item.version_number === savedVersion(saved)} onClick={() => restore.mutate(item.version_number)}>Restore</Button>
        </div>)}</div> : <Empty title="No versions" />}</Result>
      <Link href={`/workflows/${initial.id}`} className="text-link inline-flex items-center gap-1">View workflow <ChevronRight size={15} /></Link>
    </Popup>}
  </>;
}

function publication(draft: Draft): Draft {
  return { name: draft.name, description: draft.description, enabled: draft.enabled, graph: draft.graph, layout: draft.layout };
}

function savedVersion(draft: Draft) {
  return "current_version" in draft ? draft.current_version : undefined;
}

function ConfigFields({ step, definition, jobs, channels, change, invalid }: {
  step: Step; definition: Definition; jobs: Schema<"JobPage">["items"]; channels: Schema<"Channel">[];
  change: (config: Config) => void; invalid: (field: string, value: boolean) => void;
}) {
  const properties = (definition.config_schema.properties ?? {}) as Record<string, Property>;
  const config = step.config ?? {};
  function set(field: string, value: Value) { change({ ...config, [field]: value }); }
  return <>{Object.entries(properties).map(([field, property]) => {
    const value = config[field] ?? property.default;
    const schema = property.anyOf?.find((choice) => choice.type !== "null") ?? property;
    const options = schema.enum ?? (schema.const === undefined ? undefined : [schema.const]);
    const title = label(field);
    if (field === "job_id" || field === "channel_id") {
      const choices = field === "job_id" ? jobs.filter((job) => job.enabled) : channels.filter((channel) => channel.enabled);
      return <Field label={title} key={field}><select value={typeof value === "string" ? value : ""} onChange={(event) => set(field, event.target.value || null)}>
        <option value="">{field === "job_id" ? "Choose a job" : "Built-in in-app history"}</option>
        {typeof value === "string" && !choices.some((choice) => choice.id === value) && <option value={value}>Current selection</option>}
        {choices.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
      </select></Field>;
    }
    if (options) return <Field label={title} key={field}><select value={String(value ?? "")} onChange={(event) => set(field, event.target.value)}>
      {options.map((item) => <option key={String(item)} value={String(item)}>{label(String(item))}</option>)}
    </select></Field>;
    if (schema.type === "boolean") return <label className="workflow-check" key={field}><input type="checkbox" checked={value === true}
      onChange={(event) => set(field, event.target.checked)} /> {title}</label>;
    if (schema.type === "integer" || schema.type === "number") return <Field label={title} key={field}><input type="number"
      min={schema.minimum} max={schema.maximum} value={typeof value === "number" ? value : ""}
      onChange={(event) => set(field, event.target.value ? Number(event.target.value) : null)} /></Field>;
    if (field === "template") return <Field label="Message template" hint="Use supported variables such as {{workflow.name}}." key={field}>
      <textarea rows={4} maxLength={1500} value={String(value ?? "")} onChange={(event) => set(field, event.target.value)} />
    </Field>;
    if (schema.type === "string") return <Field label={title} key={field}><input value={String(value ?? "")}
      onChange={(event) => set(field, event.target.value)} /></Field>;
    const refs = definition.config_schema.$defs as Record<string, unknown> | undefined;
    return <div className="form-stack" key={field}><JsonInput
      title={title} value={value ?? (schema.type === "array" ? [] : {})}
      onValue={(result) => { if (result === undefined) invalid(field, true); else { invalid(field, false); set(field, result); } }} />
      {refs && <details className="workflow-settings"><summary>Configuration schema</summary><pre className="json">{JSON.stringify(refs, null, 2)}</pre></details>}
    </div>;
  })}</>;
}

function JsonInput({ title, value, onValue }: { title: string; value: Value; onValue: (result: Value | undefined) => void }) {
  const [invalid, setInvalid] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  return <Field label={title} hint={invalid ?? "JSON configuration"}>
    <textarea rows={4} spellCheck={false} aria-invalid={!!invalid} value={editing ?? JSON.stringify(value, null, 2)}
      onBlur={() => { if (!invalid) setEditing(null); }}
      onChange={(event) => {
        const next = event.target.value;
        setEditing(next);
        try {
          const parsed = z.json().parse(JSON.parse(next));
          setInvalid(null); onValue(parsed);
        } catch {
          setInvalid("Enter valid JSON to save or validate.");
          onValue(undefined);
        }
      }} />
  </Field>;
}
