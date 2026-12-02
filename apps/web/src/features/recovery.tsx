"use client";

import Link from "next/link";
import { useState } from "react";
import { useTime } from "@/components/providers";
import { Action, DataTable, Empty, Field, Heading, Json, Pagination, Result, Section, Status, activeRecovery, label, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";
import { Details, JobLink, JobSelect, PAGE_SIZE, jobPath, useJobs } from "./shared";

type Attempt = Schema<"RecoveryView">;
type Candidate = Schema<"CandidateView">;
const states = ["queued", "analyzing", "ai_queued", "awaiting_approval", "approval_queued", "verifying", "recovered", "rolled_back", "failed", "rejected", "cancelled"];
const score = (value: number | null | undefined) => value == null ? "—" : `${Math.round(value * 100)} / 100`;

export function RecoveryList({ jobId }: { jobId?: string }) {
  const date = useTime();
  const [page, setPage] = useState(1);
  const [job, setJob] = useState(jobId ?? "");
  const [status, setStatus] = useState("");
  const data = useResource<Schema<"RecoveryPage">>("/api/v1/recovery-attempts", {
    job_id: job, status, offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE,
  }, (result) => result.items.some((entry) => activeRecovery(entry.status)));
  const metrics = useResource<Schema<"RecoveryMetrics">>("/api/v1/recovery/metrics", { days: 30 }, 20_000, !jobId);
  const jobs = useJobs();
  const names = new Map(jobs.data?.items.map((entry) => [entry.id, entry.name]));
  return <>
    {!jobId && <Heading title="Recovery center" description="Review selector drift, approve validated changes, and track verification." />}
    <div className="stack">
      {!jobId && <Result resource={metrics}>{({ statuses }) => <div className="stats">
        {([
          ["Attempts · 30 days", Object.values(statuses).reduce((sum, value) => sum + (value ?? 0), 0)],
          ["Awaiting approval", statuses.awaiting_approval ?? 0],
          ["Verified recoveries", statuses.recovered ?? 0],
          ["Failed attempts", statuses.failed ?? 0],
          ["Rollbacks", statuses.rolled_back ?? 0],
        ] as const).map(([name, count]) => <div key={name} className="stat"><span className="stat-label">{name}</span><strong>{count}</strong></div>)}
      </div>}</Result>}
      <Section title="Recovery attempts">
        <div className="filter-bar">
          {!jobId && <JobSelect value={job} onChange={(value) => { setJob(value); setPage(1); }} />}
          <Field label="Status"><select value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
            <option value="">All statuses</option>{states.map((state) => <option key={state} value={state}>{label(state)}</option>)}
          </select></Field>
        </div>
        <Result resource={data}>{(result) => <>
          <DataTable items={result.items} empty="No attempts match these filters" columns={[
            { header: "Failure", cell: ({ row }) => <Link className="table-link" href={`/recovery/${row.original.id}`}>{label(row.original.failure_category)}</Link> },
            { header: "Job", cell: ({ row }) => <JobLink id={row.original.job_id} name={names.get(row.original.job_id)} /> },
            { header: "Original run", cell: ({ row }) => <Link className="table-link mono" href={`/executions/${row.original.original_run_id}`}>{row.original.original_run_id.slice(0, 8)}</Link> },
            { header: "Affected fields", cell: ({ row }) => row.original.diagnostic.fields?.join(", ") || "—" },
            { header: "Analysis", cell: ({ row }) => row.original.ai_assistance_used ? "Local AI consulted" : "Deterministic" },
            { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
            { header: "Top score", cell: ({ row }) => score(row.original.confidence_score) },
            { header: "Created", cell: ({ row }) => date(row.original.created_at) },
          ]} />
          <Pagination page={page} onPage={setPage} items={result.items.length} perPage={PAGE_SIZE} />
        </>}</Result>
      </Section>
    </div>
  </>;
}

export function SelectorComparison({ originalSelectors, originalContainer, candidate }: {
  originalSelectors: Schema<"Diagnostic">["original_selectors"];
  originalContainer?: string;
  candidate: Pick<Candidate, "plan" | "generation_method" | "score_breakdown" | "validation_score" | "evidence_summary">;
}) {
  const original = originalSelectors || {};
  return <div className="stack">
    <div className="two-col">
      <div className="item-card"><h3 className="font-semibold">Original selectors</h3>
        {candidate.plan.fields?.map((change) => <div key={change.field}><div className="muted">{change.field}</div><code className="mono">{original[change.field] ?? "Unavailable"}</code></div>)}
        {originalContainer && <div><span className="muted">Record container </span><code className="mono">{originalContainer}</code></div>}
      </div>
      <div className="item-card"><h3 className="font-semibold">Proposed selectors</h3>
        {candidate.plan.fields?.map((change) => <div key={change.field}><div className="muted">{change.field} · {change.kind}</div><code className="mono">{change.selector}</code></div>)}
        {candidate.plan.container && <div><span className="muted">Record container </span><code className="mono">{candidate.plan.container}</code></div>}
      </div>
    </div>
    <Details entries={[
      ["Generator", label(candidate.generation_method)], ["Validation score", score(candidate.validation_score)],
      ["Records checked", String(candidate.evidence_summary.records ?? "—")],
      ["Independent samples", String(candidate.evidence_summary.independent_samples ?? "—")],
    ]} />
    <div className="two-col">
      <div><h3 className="font-semibold mb-2">Score breakdown</h3><Details entries={Object.entries(candidate.score_breakdown).map(([field, value]) => [label(field), score(value)])} /></div>
      <div><h3 className="font-semibold mb-2">Matching evidence</h3><Json value={candidate.evidence_summary} /></div>
    </div>
  </div>;
}

export function RecoveryDetails({ id }: { id: string }) {
  const date = useTime();
  const [chosen, setChosen] = useState("");
  const path = `/api/v1/recovery-attempts/${id}`;
  const attempt = useResource<Attempt>(path, undefined, (data) => activeRecovery(data.status));
  const candidates = useResource<Candidate[]>(`${path}/candidates`, { limit: 60 }, attempt.data && activeRecovery(attempt.data.status) ? 3500 : undefined);
  const events = useResource<Schema<"EventView">[]>(`${path}/events`, { limit: 60 }, attempt.data && activeRecovery(attempt.data.status) ? 3500 : undefined);
  const versions = useResource<Schema<"JobVersionResponse">[]>(`${jobPath(attempt.data?.job_id ?? "")}/versions`, undefined, undefined, !!attempt.data?.job_id);
  return <Result resource={attempt}>{(data) => {
    const sourceVersion = versions.data?.find((version) => version.id === data.source_job_version_id);
    const verifiedVersion = versions.data?.find((version) => version.id === data.promoted_job_version_id);
    const rollback = versions.data?.find((version) => version.id === data.rollback_job_version_id);
    const sourceFields = (sourceVersion?.extraction_schema.fields ?? []) as Schema<"ExtractionField">[];
    const originalSelectors = {
      ...Object.fromEntries(sourceFields.map((field) => [field.name, field.selector])),
      ...data.diagnostic.original_selectors,
    };
    const originalContainer = sourceVersion?.configuration.record_container;
    return <>
      <Heading title={label(data.failure_category)} description="Selector recovery attempt" actions={<>
        <Status value={data.status} />
        <Link className="button button-secondary" href={`/executions/${data.original_run_id}`}>Original run</Link>
        {data.verification_run_id && <Link className="button button-secondary" href={`/executions/${data.verification_run_id}`}>Verification run</Link>}
      </>} />
      <div className="stack">
        <Section title="Failure and outcome">
          <Details entries={[
            ["Job", <JobLink key="job" id={data.job_id} />],
            ["Affected fields", data.diagnostic.fields?.join(", ") || (data.diagnostic.container_missing ? "Record container" : "—")],
            ["Historical samples", data.diagnostic.historical_samples],
            ["Source version", sourceVersion ? `Version ${sourceVersion.version_number}` : data.source_job_version_id],
            ["Promoted version", verifiedVersion?.version_number],
            ["Rollback version", rollback ? <Link key="rollback" className="table-link" href={`/jobs/${data.job_id}?tab=versions`}>Version {rollback.version_number}</Link> : null],
            ["Started", date(data.started_at)], ["Completed", date(data.completed_at)], ["Result code", data.error_code],
          ]} />
          {!!data.summary?.ambiguous && <p className="notice mt-3">Multiple plausible plans require explicit review.</p>}
          <div className="actions mt-3">
            {["queued", "analyzing", "ai_queued", "approval_queued", "awaiting_approval"].includes(data.status) &&
              <Action title="Cancel recovery" confirmation="Cancel this analysis or pending review." invoke={() => api(`${path}/cancel`, { method: "POST" })} />}
            {["failed", "rolled_back", "cancelled"].includes(data.status) &&
              <Action title="Retry recovery" invoke={() => api(`${path}/retry`, { method: "POST" })} />}
          </div>
        </Section>
        <Section title="Selector comparison">
          <Result resource={candidates}>{(rows) => {
            const relevant = data.status === "awaiting_approval" ? rows.filter((row) => row.generation === data.generation) : rows;
            const selected = relevant.find((row) => row.id === chosen) ?? relevant.find((row) => row.id === data.selected_candidate_id) ?? relevant[0];
            return selected ? <div className="stack">
              <Field label="Candidate"><select value={selected.id} onChange={(event) => setChosen(event.target.value)}>
                {relevant.map((item, index) => <option key={item.id} value={item.id}>{index + 1} · {label(item.generation_method)} · {score(item.validation_score)}</option>)}
              </select></Field>
              <SelectorComparison originalSelectors={originalSelectors} originalContainer={typeof originalContainer === "string" ? originalContainer : undefined} candidate={selected} />
              {data.status === "awaiting_approval" && <div className="actions">
                <Action title="Approve candidate" variant="primary" successMessage="Approval submitted" confirmation="Create an immutable configuration version and queue an independent verification run."
                  invoke={() => api(`${path}/approve`, { method: "POST", body: { candidate_id: selected.id } })} />
                <Action title="Reject proposal" variant="danger" confirmation="Reject this recovery proposal and keep the current job version."
                  invoke={() => api(`${path}/reject`, { method: "POST" })} />
              </div>}
            </div> : <Empty title="No validated candidates available" />;
          }}</Result>
        </Section>
        <Section title="Recovery timeline"><Result resource={events}>{(items) => <DataTable items={items} empty="No events recorded" columns={[
          { header: "Event", cell: ({ row }) => label(row.original.event_type) },
          { header: "Time", cell: ({ row }) => date(row.original.created_at) },
          { header: "Details", cell: ({ row }) => <details><summary>Inspect</summary><Json value={row.original.event_metadata} /></details> },
        ]} />}</Result></Section>
      </div>
    </>;
  }}</Result>;
}
