"use client";

import Link from "next/link";
import { useState } from "react";
import { useTime } from "@/components/providers";
import { Action, DataTable, Field, Heading, Pagination, Result, Section, Status, activeRun, label, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";
import { Details, JobLink, JobSelect, milliseconds, PAGE_SIZE, useJobs } from "./shared";
import { RecordsExplorer } from "./records";

const runStatuses = ["pending", "queued", "running", "retrying", "succeeded", "partially_succeeded", "failed", "cancelled"];
const triggers = ["manual", "async", "scheduled", "replay"];

export function ExecutionList({ jobId, initialJobId, version }: { jobId?: string; initialJobId?: string; version?: string }) {
  const time = useTime();
  const jobs = useJobs();
  const [job, setJob] = useState(jobId ?? initialJobId ?? "");
  const [status, setStatus] = useState("");
  const [trigger, setTrigger] = useState("");
  const [after, setAfter] = useState("");
  const [before, setBefore] = useState("");
  const [page, setPage] = useState(1);
  const runs = useResource<Schema<"RunPage">>("/api/v1/runs", {
    page, page_size: PAGE_SIZE, status, job_id: job, trigger_type: trigger,
    version_number: version && /^[1-9][0-9]{0,8}$/.test(version) ? version : undefined,
    created_after: after ? `${after}T00:00:00Z` : undefined,
    created_before: before ? `${before}T00:00:00Z` : undefined,
  }, (result) => result.items.some((run) => activeRun(run.status)));
  const names = new Map(jobs.data?.items.map((entry) => [entry.id, entry.name]));
  return <>
    {!jobId && <Heading title="Executions" description={version ? `Executions for configuration version ${version}.` : "Follow queued work, retries, and completed runs."} />}
    <Section title="Run history">
      <div className="filter-bar">
        {!jobId && <JobSelect value={job} onChange={(value) => { setJob(value); setPage(1); }} />}
        <Field label="Status"><select value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
          <option value="">All statuses</option>{runStatuses.map((value) => <option key={value} value={value}>{label(value)}</option>)}
        </select></Field>
        <Field label="Trigger"><select value={trigger} onChange={(event) => { setTrigger(event.target.value); setPage(1); }}>
          <option value="">All triggers</option>{triggers.map((value) => <option key={value} value={value}>{label(value)}</option>)}
        </select></Field>
        <Field label="From (UTC)"><input type="date" value={after} onChange={(event) => { setAfter(event.target.value); setPage(1); }} /></Field>
        <Field label="Before (UTC)"><input type="date" value={before} onChange={(event) => { setBefore(event.target.value); setPage(1); }} /></Field>
      </div>
      <Result resource={runs}>{(result) => <>
        <DataTable items={result.items} empty="No executions match these filters" columns={[
          { header: "Run", cell: ({ row }) => <Link className="table-link mono" href={`/executions/${row.original.id}`}>{row.original.id.slice(0, 8)}</Link> },
          { header: "Job", cell: ({ row }) => <JobLink id={row.original.job_id} name={names.get(row.original.job_id)} /> },
          { header: "Trigger", cell: ({ row }) => label(row.original.trigger_type) },
          { header: "Version", accessorKey: "configuration_version" },
          { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
          { header: "Started", cell: ({ row }) => time(row.original.started_at) },
          { header: "Duration", cell: ({ row }) => milliseconds(row.original.duration_ms) },
          { header: "Pages", accessorKey: "pages_processed" },
          { header: "Records", accessorKey: "records_extracted" },
          { header: "Retries", accessorKey: "retry_count" },
        ]} />
        <Pagination page={page} onPage={setPage} total={result.total} perPage={PAGE_SIZE} items={result.items.length} />
      </>}</Result>
    </Section>
  </>;
}

export function RunDetails({ id }: { id: string }) {
  const time = useTime();
  const path = `/api/v1/runs/${id}`;
  const run = useResource<Schema<"RunResponse">>(path, undefined, (item) => activeRun(item.status));
  const attempts = useResource<Schema<"AttemptResponse">[]>(`${path}/attempts`, undefined, run.data && activeRun(run.data.status) ? 3500 : undefined);
  const recovery = useResource<Schema<"RecoveryPage">>("/api/v1/recovery-attempts", { original_run_id: id }, (r) => r.items.some((item) => item.status === "queued"));
  return <Result resource={run}>{(item) => <>
    <Heading title="Execution details" description={item.id} actions={<><Status value={item.status} />
      {activeRun(item.status) && !item.cancellation_requested_at && <Action title="Cancel run" confirmation="Request cancellation at the next safe execution boundary." invoke={() => api(`${path}/cancel`, { method: "POST" })} />}
      <Link href={`/jobs/${item.job_id}`} className="button button-secondary">Open job</Link></>} />
    <div className="stack">
      <Section title="Run lifecycle"><Details entries={[
        ["Trigger", label(item.trigger_type)], ["Configuration version", item.configuration_version],
        ["Submitted", time(item.created_at)], ["Queued", time(item.queued_at)],
        ["Started", time(item.started_at)], ["Finished", time(item.finished_at)],
        ["Duration", milliseconds(item.duration_ms)], ["Processed pages", item.pages_processed],
        ["Extracted records", item.records_extracted], ["Retries", `${item.retry_count} / ${item.maximum_attempts}`],
        ["Retry reason", item.retry_reason], ["Error", item.error_message ?? item.error_code],
        ["Correlation ID", item.correlation_id],
      ]} /></Section>
      <Section title="Execution attempts"><Result resource={attempts}>{(rows) => <DataTable items={rows} empty="No worker attempts recorded" columns={[
        { header: "Attempt", accessorKey: "attempt_number" }, { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
        { header: "Started", cell: ({ row }) => time(row.original.started_at) }, { header: "Duration", cell: ({ row }) => milliseconds(row.original.duration_ms) },
        { header: "Error", cell: ({ row }) => row.original.error_code ?? "—" },
        ...(rows.some((entry) => entry.worker_id) ? [{ header: "Worker", accessorKey: "worker_id" }] : []),
      ]} />}</Result></Section>
      <Section title="Recovery"><Result resource={recovery}>{(result) => result.items.length
        ? <div className="linked-list">{result.items.map((entry) => <Link key={entry.id} href={`/recovery/${entry.id}`}><strong>{label(entry.failure_category)}</strong><Status value={entry.status} /></Link>)}</div>
        : item.recovery_diagnostic?.eligible
          ? <Action title="Request recovery" invoke={() => api(`${path}/recover`, { method: "POST" })} />
          : <p className="muted">No selector recovery linked to this run.</p>}</Result></Section>
      <RecordsExplorer jobId={item.job_id} runId={item.id} embedded />
    </div>
  </>}</Result>;
}
