"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ReactFlowProvider } from "@xyflow/react";
import { useMutation } from "@tanstack/react-query";
import { Boxes, CalendarClock, CirclePlay, Download, GitBranch, Pencil, Plus } from "lucide-react";
import { useState } from "react";
import { useTime } from "@/components/providers";
import { Action, Button, DataTable, Empty, Failure, Field, Heading, Json, Pagination, Result, Section, Status, activeRun, label, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";
import { GraphCanvas } from "./graph";

const pageSize = 25;

export function WorkflowList() {
  const time = useTime();
  const [page, setPage] = useState(1);
  const items = useResource<Schema<"WorkflowSummary">[]>("/api/v1/workflows", { offset: (page - 1) * pageSize, limit: pageSize });
  return <>
    <Heading title="Workflows" description="Build, schedule, and inspect your scraping pipelines." actions={<>
      <Link href="/workflow-templates" className="button button-secondary"><Boxes size={16} /> Templates</Link>
      <Link href="/workflows/new" className="button button-primary"><Plus size={16} /> New workflow</Link>
    </>} />
    <Section title="Your workflows"><Result resource={items}>{(data) => <>
      <DataTable items={data} empty="No workflows yet" columns={[
        { header: "Workflow", cell: ({ row }) => <div className="workflow-table-name"><GitBranch size={17} /><div>
          <Link href={`/workflows/${row.original.id}`} className="table-link">{row.original.name}</Link>
          {row.original.description && <p>{row.original.description}</p>}
        </div></div> },
        { header: "Status", cell: ({ row }) => <Status value={row.original.enabled ? "enabled" : "disabled"} /> },
        { header: "Version", cell: ({ row }) => `v${row.original.current_version}` },
        { header: "Next scheduled run", cell: ({ row }) => row.original.next_run_at ? time(row.original.next_run_at) : "—" },
        { header: "Updated", cell: ({ row }) => time(row.original.updated_at) },
      ]} />
      <Pagination page={page} onPage={setPage} perPage={pageSize} items={data.length} />
    </>}</Result></Section>
  </>;
}

export function WorkflowDetails({ id, showRuns = false }: { id: string; showRuns?: boolean }) {
  const router = useRouter();
  const time = useTime();
  const path = `/api/v1/workflows/${id}`;
  const resource = useResource<Schema<"WorkflowDetail">>(path);
  const history = useResource<Schema<"Occurrence">[]>(`${path}/occurrences`, { limit: 15 }, undefined, !showRuns);
  const [selected, select] = useState<string>();
  const execute = useMutation({
    mutationFn: () => api<Schema<"Run">>(`${path}/execute`, { method: "POST", idempotencyKey: crypto.randomUUID() }),
    onSuccess(run) { router.push(`/workflow-runs/${run.id}`); },
  });
  return <Result resource={resource}>{(workflow) => <>
    <Heading title={showRuns ? `${workflow.name} runs` : workflow.name} description={workflow.description || undefined} actions={<>
      <Link href={showRuns ? `/workflows/${id}` : `/workflows/${id}/runs`} className="button button-secondary">{showRuns ? "Workflow" : "Run history"}</Link>
      {!workflow.archived_at && <Link href={`/workflows/${id}/edit`} className="button button-secondary"><Pencil size={16} /> Edit workflow</Link>}
      <Button disabled={!workflow.enabled || execute.isPending} aria-busy={execute.isPending} onClick={() => execute.mutate()}><CirclePlay size={17} /> Execute</Button>
    </>} />
    <div className="stack">
      {execute.error && <Failure error={execute.error} />}
      {!showRuns && <>
        <Section title="Published workflow" right={<div className="actions"><span className="pill">Version {workflow.current_version}</span><Status value={workflow.enabled ? "enabled" : "disabled"} /></div>}>
          <div className="workflow-view">
            <ReactFlowProvider><GraphCanvas graph={workflow.graph} layout={workflow.layout}
              selected={selected} onNodeClick={(_, node) => select(node.id)} /></ReactFlowProvider>
            {selected && <aside className="workflow-inspector"><h3>{workflow.graph.nodes.find((item) => item.id === selected)?.name}</h3>
              <Json value={workflow.graph.nodes.find((item) => item.id === selected)?.config} /></aside>}
          </div>
        </Section>
        {workflow.graph.nodes.some((node) => node.type === "schedule_trigger") && <Section title="Schedule occurrences"
          right={workflow.next_run_at && <span className="pill"><CalendarClock size={15} /> {time(workflow.next_run_at)}</span>}>
          <Result resource={history}>{(data) => <DataTable items={data} empty="No scheduled occurrences yet" columns={[
            { header: "Scheduled for", cell: ({ row }) => time(row.original.scheduled_for) },
            { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
            { header: "Outcome", cell: ({ row }) => row.original.run_id ? <Link className="table-link" href={`/workflow-runs/${row.original.run_id}`}>View run</Link> : label(row.original.reason ?? "—") },
          ]} />}</Result>
        </Section>}
        {!workflow.archived_at && <div><Action title="Archive workflow" variant="danger" confirmation="Archive this workflow and disable its schedule? Execution history stays available."
          invoke={() => api(path, { method: "DELETE" })} onSuccess={() => router.push("/workflows")} /></div>}
      </>}
      <WorkflowRuns id={id} summary={!showRuns} />
    </div>
  </>}</Result>;
}

function WorkflowRuns({ id, summary }: { id: string; summary: boolean }) {
  const time = useTime();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const limit = summary ? 6 : pageSize;
  const data = useResource<Schema<"Run">[]>(`/api/v1/workflows/${id}/runs`, {
    offset: (page - 1) * limit, limit, status,
  }, (items) => items.some((item) => activeRun(item.status)));
  return <Section title={summary ? "Recent runs" : "Workflow run history"} right={summary
    ? <Link href={`/workflows/${id}/runs`} className="text-link">All runs</Link>
    : <select aria-label="Run status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
      <option value="">All statuses</option>{["queued", "running", "succeeded", "partially_succeeded", "failed", "cancelled"].map((state) => <option key={state} value={state}>{label(state)}</option>)}
    </select>}>
    <Result resource={data}>{(items) => <>
      <DataTable items={items} empty="No runs match" columns={[
        { header: "Run", cell: ({ row }) => <Link className="table-link" href={`/workflow-runs/${row.original.id}`}>{row.original.id.slice(0, 8)}</Link> },
        { header: "Trigger", cell: ({ row }) => label(row.original.trigger_type) },
        { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
        { header: "Submitted", cell: ({ row }) => time(row.original.created_at) },
        { header: "Duration", cell: ({ row }) => duration(row.original.started_at, row.original.finished_at) },
      ]} />
      {!summary && <Pagination page={page} onPage={setPage} perPage={limit} items={items.length} />}
    </>}</Result>
  </Section>;
}

function duration(started: string | null, finished: string | null) {
  if (!started || !finished) return "—";
  const milliseconds = Math.max(0, Date.parse(finished) - Date.parse(started));
  return milliseconds < 1000 ? `${milliseconds} ms` : `${(milliseconds / 1000).toFixed(1)} s`;
}

export function WorkflowRun({ id }: { id: string }) {
  const [selected, select] = useState<string>();
  const [page, setPage] = useState(1);
  const time = useTime();
  const path = `/api/v1/workflow-runs/${id}`;
  const run = useResource<Schema<"RunDetail">>(path, undefined, (value) => activeRun(value.status));
  const nodes = useResource<Schema<"Node">[]>(`${path}/nodes`, undefined, (items) =>
    items.some((item) => !["succeeded", "failed", "skipped", "cancelled"].includes(item.status)));
  const node = nodes.data?.find((item) => item.node_id === selected);
  const events = useResource<Schema<"Event">[]>(`${path}/events`, { offset: (page - 1) * pageSize, limit: pageSize },
    run.data && activeRun(run.data.status) ? 2500 : undefined);
  const artifact = node?.output?.artifact_id;
  return <Result resource={run}>{(data) => <>
    <Heading title={data.name} description={`Run ${id.slice(0, 8)} · Version ${data.version_number} · ${label(data.trigger_type)} trigger`} actions={<>
      <Link href={`/workflows/${data.workflow_id}/runs`} className="button button-secondary">Run history</Link>
      {activeRun(data.status) && <Action title="Cancel workflow run" variant="danger"
        confirmation="Cancel this execution and request cancellation of its unfinished scraping runs?"
        invoke={() => api(`${path}/cancel`, { method: "POST" })} />}
    </>} />
    <div className="stack">
      <Section title="Execution graph" right={<Status value={data.status} />}>
        <Result resource={nodes}>{(steps) => <div className="workflow-view">
          <ReactFlowProvider><GraphCanvas graph={data.graph} layout={data.layout} selected={selected}
            onNodeClick={(_, value) => select(value.id)} states={new Map(steps.map((step) => [step.node_id, step.status]))} /></ReactFlowProvider>
          <aside className="workflow-inspector">
            {node ? <>
              <h3>{data.graph.nodes.find((step) => step.id === node.node_id)?.name}</h3>
              <Status value={node.status} />
              <dl className="workflow-run-fields"><dt>Attempts</dt><dd>{node.attempt_count}</dd>
                <dt>Started</dt><dd>{node.started_at ? time(node.started_at) : "—"}</dd>
                <dt>Duration</dt><dd>{duration(node.started_at, node.finished_at)}</dd>
                {node.error_code && <><dt>Reason</dt><dd>{label(node.error_code)}</dd></>}
                {node.delivery_status && <><dt>Delivery</dt><dd><Status value={node.delivery_status} /></dd></>}
              </dl>
              {node.linked_scraping_run_id && <Link className="text-link" href={`/executions/${node.linked_scraping_run_id}`}>View scraping run</Link>}
              {node.recovery_attempt_id && <Link className="text-link" href={`/recovery/${node.recovery_attempt_id}`}>View recovery attempt</Link>}
              {!!node.input_reference && <details className="workflow-settings"><summary>Input reference</summary><Json value={node.input_reference} /></details>}
              {!!node.output && <details className="workflow-settings"><summary>Output summary</summary><Json value={node.output} /></details>}
              {typeof artifact === "string" && <a className="button button-secondary" href={`${path}/artifacts/${artifact}`} download><Download size={16} /> Download output</a>}
            </> : <Empty title="Select a step" description="Inspect inputs, outputs, and execution attempts." />}
          </aside>
        </div>}</Result>
      </Section>
      <Section title="Execution events"><Result resource={events}>{(items) => <>
        <DataTable items={items} empty="No events" columns={[
          { header: "Event", cell: ({ row }) => label(row.original.event_type) },
          { header: "Step", cell: ({ row }) => {
            const step = nodes.data?.find((item) => item.id === row.original.node_run_id);
            if (!step) return "—";
            const name = data.graph.nodes.find((item) => item.id === step.node_id)?.name;
            return <Button variant="ghost" onClick={() => select(step.node_id)}>{name ?? step.node_type}</Button>;
          } },
          { header: "Detail", cell: ({ row }) => Object.entries(row.original.detail).filter(([, value]) => value !== null).map(([name, value]) => `${label(name)} ${String(value)}`).join(" · ") || "—" },
          { header: "Recorded", cell: ({ row }) => time(row.original.created_at) },
        ]} />
        <Pagination page={page} onPage={setPage} perPage={pageSize} items={items.length} />
      </>}</Result></Section>
    </div>
  </>}</Result>;
}

export function WorkflowTemplates() {
  const templates = useResource<Schema<"Template">[]>("/api/v1/workflow-templates");
  return <>
    <Heading title="Workflow templates" description="Start with a graph you can configure for jobs in your workspace." />
    <Result resource={templates}>{(data) => <div className="workflow-template-grid">
      {data.map((item) => <TemplateCard key={item.id} template={item} />)}
    </div>}</Result>
  </>;
}

function TemplateCard({ template }: { template: Schema<"Template"> }) {
  const router = useRouter();
  const [job, setJob] = useState("");
  const [channel, setChannel] = useState("");
  const jobs = useResource<Schema<"JobPage">>("/api/v1/jobs", { page_size: 100 });
  const channels = useResource<Schema<"Channel">[]>("/api/v1/notification-channels", { limit: 100 }, undefined, template.uses_notifications);
  const create = useMutation({
    mutationFn: () => api<Schema<"WorkflowDetail">>(`/api/v1/workflow-templates/${template.id}/instantiate`, {
      method: "POST", body: { job_id: job, channel_id: channel || null },
    }),
    onSuccess(workflow) { router.push(`/workflows/${workflow.id}/edit`); },
  });
  const Icon = template.scheduled ? CalendarClock : Boxes;
  return <article className="panel workflow-template">
    <div className="workflow-template-icon"><Icon size={22} /></div>
    <div><h2>{template.name}</h2><p>{template.description}</p></div>
    <Field label={template.requires_hybrid ? "Hybrid scraping job" : "Scraping job"}><select value={job} onChange={(event) => setJob(event.target.value)}>
      <option value="">Choose a job</option>
      {jobs.data?.items.filter((item) => item.enabled).map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></Field>
    {template.uses_notifications && <Field label="Notification channel"><select value={channel} onChange={(event) => setChannel(event.target.value)}>
      <option value="">In-app history</option>{channels.data?.filter((item) => item.enabled).map((item) =>
        <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></Field>}
    {create.error && <Failure error={create.error} />}
    <Button disabled={!job || create.isPending} onClick={() => create.mutate()}><Plus size={16} /> Use template</Button>
  </article>;
}
