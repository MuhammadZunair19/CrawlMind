"use client";

import { useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";
import { useState } from "react";
import { useTime } from "@/components/providers";
import { Action, Button, DataTable, Field, Heading, Pagination, Result, Section, Status, label, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";
import { Details, PAGE_SIZE } from "./shared";

export function DeadLetterList() {
  const date = useTime();
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState("");
  const [draft, setDraft] = useState("");
  const [status, setStatus] = useState("");
  const result = useResource<Schema<"DeadLetterPage">>("/api/v1/dead-letters", { page, page_size: PAGE_SIZE, search, status });
  return <>
    <Heading title="Dead letters" description="Inspect exhausted executions, resolve their records, or replay eligible runs." />
    <Section title="Quarantined executions">
      <form className="filter-bar" onSubmit={(event) => { event.preventDefault(); setSearch(draft.trim()); setPage(1); }}>
        <Field label="Failure search"><input value={draft} maxLength={100} onChange={(event) => setDraft(event.target.value)} placeholder="Code or category" /></Field>
        <Field label="Status"><select value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
          <option value="">All statuses</option>{["open", "resolved", "replayed"].map((item) => <option key={item} value={item}>{label(item)}</option>)}
        </select></Field>
        <Button variant="secondary" type="submit">Search</Button>
      </form>
      <Result resource={result}>{(data) => <><DataTable items={data.items} empty="No dead letters match these filters" columns={[
        { header: "Failure", cell: ({ row }) => <Link className="table-link" href={`/dead-letters/${row.original.id}`}>{label(row.original.failure_category)}</Link> },
        { header: "Run", cell: ({ row }) => <Link className="table-link mono" href={`/executions/${row.original.run_id}`}>{row.original.run_id.slice(0, 8)}</Link> },
        { header: "Error", cell: ({ row }) => <span className="truncate" title={row.original.error_message}>{row.original.error_message}</span> },
        { header: "Attempts", accessorKey: "attempt_count" },
        { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
        { header: "Created", cell: ({ row }) => date(row.original.created_at) },
      ]} /><Pagination page={page} onPage={setPage} total={data.total} perPage={PAGE_SIZE} items={data.items.length} /></>}</Result>
    </Section>
  </>;
}

export function DeadLetterDetails({ id }: { id: string }) {
  const time = useTime();
  const router = useRouter();
  const path = `/api/v1/dead-letters/${id}`;
  const resource = useResource<Schema<"DeadLetterResponse">>(path);
  const run = useResource<Schema<"RunResponse">>(`/api/v1/runs/${resource.data?.run_id ?? ""}`, undefined, undefined, !!resource.data);
  return <Result resource={resource}>{(entry) => <>
    <Heading title={label(entry.failure_category)} description="Dead-letter details" actions={<>
      <Status value={entry.status} />
      {entry.status === "open" && <>
        <Action title="Replay run" variant="primary" successMessage="Replay submitted" confirmation="Replay using the original permitted configuration. The job must be enabled and have capacity for another execution."
          invoke={() => api<Schema<"RunResponse">>(`${path}/replay`, { method: "POST" })}
          onSuccess={(value) => router.push(`/executions/${(value as Schema<"RunResponse">).id}`)} />
        <Action title="Resolve" confirmation="Mark this dead letter resolved without queuing another run."
          invoke={() => api(`${path}/resolve`, { method: "POST" })} />
      </>}
    </>} />
    <Section title="Failure details"><Details entries={[
      ["Job", run.data ? <Link key="job" className="table-link" href={`/jobs/${run.data.job_id}`}>Open job</Link> : "—"],
      ["Original run", <Link key="run" className="table-link" href={`/executions/${entry.run_id}`}>{entry.run_id}</Link>],
      ["Failure code", entry.error_code], ["Error message", entry.error_message],
      ["Execution attempts", entry.attempt_count], ["Created", time(entry.created_at)], ["Resolved", time(entry.resolved_at)],
      ["Replay run", entry.replay_run_id ? <Link key="replay" className="table-link" href={`/executions/${entry.replay_run_id}`}>{entry.replay_run_id}</Link> : null],
    ]} /></Section>
  </>}</Result>;
}

interface QueueSummary { state: string; queues: Record<string, number> | null; reason: string | null }
interface AutomationSummary {
  runs: Record<string, number>;
  oldest_unpublished_event_at: string | null;
  workers_online: number;
  workers_known: number;
  queue_metrics: QueueSummary;
  schedule_dispatcher: { state: string; poll_seconds: number };
}

export function Infrastructure() {
  const cache = useQueryClient();
  const date = useTime();
  const ready = useResource<Schema<"HealthResponse">>("/api/v1/health/ready", undefined, 15_000);
  const live = useResource<Schema<"HealthResponse">>("/api/v1/health/live", undefined, 15_000);
  const system = useResource<AutomationSummary>("/api/v1/system/automation", undefined, 15_000);
  const workers = useResource<Schema<"WorkerResponse">[]>("/api/v1/workers", undefined, 15_000);
  const ai = useResource<Schema<"LocalStatus">>("/api/v1/ai/status", undefined, 20_000);
  return <>
    <Heading title="Infrastructure" description="Inspect actual service readiness, worker heartbeats, and queue depth." actions={
      <Button variant="secondary" onClick={() => void cache.invalidateQueries()}><RefreshCw size={16} /> Refresh</Button>
    } />
    <div className="stack">
      <Section title="Service state"><Details entries={[
        ["API", <Status key="api" value={live.isPending ? "checking" : live.data ? "healthy" : "unavailable"} />],
        ["PostgreSQL", <Status key="db" value={ready.isPending ? "checking" : ready.data ? "ready" : "unavailable"} />],
        ["Valkey", <Status key="broker" value={system.isPending ? "checking" : system.data?.queue_metrics.state === "known" ? "ready" : "unavailable"} />],
        ["Local AI", <Status key="ai" value={ai.data?.state ?? (ai.isPending ? "checking" : "unavailable")} />],
        ["Scheduler", system.data ? `${label(system.data.schedule_dispatcher.state)} · ${system.data.schedule_dispatcher.poll_seconds}s interval` : "Unknown"],
      ]} /></Section>
      <Result resource={system}>{(data) => <div className="two-col">
        <Section title="Execution and outbox totals"><Details entries={[
          ...Object.entries(data.runs).map(([key, value]): [string, number] => [label(key), value]),
          ["Oldest unpublished event", date(data.oldest_unpublished_event_at)],
          ["Workers online", `${data.workers_online} of ${data.workers_known}`],
        ]} /></Section>
        <Section title="Broker queues"><Details entries={data.queue_metrics.queues
          ? Object.entries(data.queue_metrics.queues).map(([key, value]) => [label(key), value])
          : [["State", data.queue_metrics.reason ?? "Unknown"]]} /></Section>
      </div>}</Result>
      <Section title="Worker heartbeats"><Result resource={workers}>{(rows) => <DataTable items={rows} empty="No workers have reported a heartbeat" columns={[
        { header: "Worker", accessorKey: "worker_id" }, { header: "Queue", cell: ({ row }) => row.original.queues.join(", ") },
        { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
        { header: "Active attempts", accessorKey: "active_attempts" }, { header: "Concurrency", accessorKey: "concurrency" },
        { header: "Last seen", cell: ({ row }) => date(row.original.last_seen_at) },
      ]} />}</Result></Section>
      <Section title="Maintenance">
        <Action title="Reconcile stale runs" confirmation="Reconcile expired leases and runs older than the normal stale threshold."
          invoke={() => api("/api/v1/runs/reconcile-stale", { method: "POST", body: { older_than_seconds: 900 } })} />
      </Section>
    </div>
  </>;
}
