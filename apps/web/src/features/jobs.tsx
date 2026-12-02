"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Copy, Play, Plus } from "lucide-react";
import { toast } from "sonner";
import { useTime } from "@/components/providers";
import { Action, Button, DataTable, Empty, Field, Heading, Json, Pagination, Result, Section, Status, activeRun, label, useResource } from "@/components/ui";
import { api, safeExternalLink, type Schema } from "@/lib/api";
import { Details, PAGE_SIZE, jobPath } from "./shared";
import { JobWizard } from "./job-wizard";
import { ExecutionList } from "./executions";
import { RecordsExplorer } from "./records";
import { ScheduleList } from "./schedules";
import { RecoveryList } from "./recovery";

type Job = Schema<"JobResponse">;
type Version = Schema<"JobVersionResponse">;
const tabs = ["overview", "configuration", "versions", "executions", "data", "schedules", "recovery"] as const;
type Tab = typeof tabs[number];

export function JobList() {
  const time = useTime();
  const [page, setPage] = useState(1);
  const [draft, setDraft] = useState("");
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState("all");
  const [sort, setSort] = useState("updated_at");
  const jobs = useResource<Schema<"JobPage">>("/api/v1/jobs", {
    page, page_size: PAGE_SIZE, search, enabled: status === "all" || status === "archived" ? undefined : status === "enabled",
    archived: status === "archived", sort, order: sort === "name" ? "asc" : "desc",
  }, (data) => data.items.some((job) => job.latest_run_status && activeRun(job.latest_run_status)));
  return <>
    <Heading title="Scraping jobs" description="Manage versioned website configurations and queue executions." actions={<Link className="button button-primary" href="/jobs/new"><Plus size={16} /> New scraping job</Link>} />
    <Section title="Job inventory">
      <form className="filter-bar" onSubmit={(event) => { event.preventDefault(); setSearch(draft.trim()); setPage(1); }}>
        <Field label="Search jobs"><input type="search" value={draft} onChange={(event) => setDraft(event.target.value)} maxLength={100} placeholder="Name or website" /></Field>
        <Field label="Status"><select value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
          <option value="all">All current jobs</option><option value="enabled">Enabled</option><option value="disabled">Disabled</option><option value="archived">Archived</option>
        </select></Field>
        <Field label="Sort"><select value={sort} onChange={(event) => { setSort(event.target.value); setPage(1); }}>
          <option value="updated_at">Recently updated</option><option value="created_at">Recently created</option><option value="name">Name</option>
        </select></Field>
        <Button variant="secondary" type="submit">Search</Button>
      </form>
      <Result resource={jobs}>{(result) => <>
        <DataTable items={result.items} empty="No jobs match these filters" columns={[
          { header: "Job", cell: ({ row }) => <Link className="table-link" href={`/jobs/${row.original.id}`}>{row.original.name}</Link> },
          { header: "Website", cell: ({ row }) => <span className="truncate">{row.original.target_url}</span> },
          { header: "Mode", cell: ({ row }) => label(row.original.render_mode ?? "auto") },
          { header: "Strategy", cell: ({ row }) => label(row.original.extraction_strategy ?? "deterministic") },
          { header: "Latest run", cell: ({ row }) => row.original.latest_run_status ? <Status value={row.original.latest_run_status} /> : "—" },
          { header: "Version", accessorKey: "current_version" }, { header: "Records", accessorKey: "record_count" },
          { header: "Recovery", cell: ({ row }) => label(row.original.recovery_mode ?? "disabled") },
          { header: "Last execution", cell: ({ row }) => time(row.original.last_execution_at) },
        ]} />
        <Pagination page={page} onPage={setPage} total={result.total} perPage={PAGE_SIZE} items={result.items.length} />
      </>}</Result>
    </Section>
  </>;
}

export function EditJob({ id }: { id: string }) {
  const path = jobPath(id);
  const job = useResource<Job>(path);
  const version = useResource<Version>(`${path}/versions/${job.data?.current_version ?? 1}`, undefined, undefined, !!job.data);
  const policy = useResource<Schema<"RecoveryPolicy">>(`${path}/recovery-policy`, undefined, undefined, !!job.data);
  return <Result resource={job}>{(stored) => <Result resource={version}>{(snapshot) =>
    <Result resource={policy}>{(rules) => <JobWizard job={stored} version={snapshot} policy={rules} />}</Result>
  }</Result>}</Result>;
}

export function NewJob({ proposalId }: { proposalId?: string }) {
  const proposal = useResource<Schema<"OperationResponse">>(`/api/v1/ai/proposals/${proposalId ?? ""}`, undefined, undefined, !!proposalId);
  if (!proposalId) return <JobWizard />;
  return <Result resource={proposal}>{(operation) => {
    const stored = operation.result;
    const schema = (stored?.fields ? stored : stored?.schema_proposal) as Schema<"SchemaProposal"> | undefined;
    return <JobWizard proposal={schema} />;
  }}</Result>;
}

export function JobDetails({ id, initialTab }: { id: string; initialTab?: string }) {
  const [tab, setTab] = useState<Tab>(tabs.find((item) => item === initialTab) ?? "overview");
  const router = useRouter();
  const time = useTime();
  const path = jobPath(id);
  const job = useResource<Job>(path, undefined, (stored) => !!stored.latest_run_status && activeRun(stored.latest_run_status));
  const version = useResource<Version>(`${path}/versions/${job.data?.current_version ?? 1}`, undefined, undefined, !!job.data && tab === "configuration");
  const latestSuccess = useResource<Schema<"RunPage">>(`${path}/runs`, { status: "succeeded", page_size: 1 }, undefined, tab === "overview" && !!job.data);
  return <Result resource={job}>{(data) => {
    const site = safeExternalLink(data.target_url);
    return <>
      <Heading title={data.name} description={data.description || "Scraping job details"} actions={<>
        <Status value={data.archived_at ? "archived" : data.enabled ? "enabled" : "disabled"} />
        <Action title="Run now" variant="primary" successMessage="Run submitted" disabled={!data.enabled || !!data.archived_at || (!!data.latest_run_status && activeRun(data.latest_run_status))}
          invoke={() => api<Schema<"EnqueueResponse">>(`${path}/enqueue`, { method: "POST", idempotencyKey: crypto.randomUUID() })}
          onSuccess={(response) => router.push(`/executions/${(response as Schema<"EnqueueResponse">).run_id}`)} />
        {data.latest_run_id && data.latest_run_status && activeRun(data.latest_run_status) &&
          <Action title="Cancel active run" confirmation="Request cancellation at a safe execution boundary."
            invoke={() => api(`/api/v1/runs/${data.latest_run_id}/cancel`, { method: "POST" })} />}
        {!data.archived_at && <Link className="button button-secondary" href={`/jobs/${id}/edit`}>Edit job</Link>}
      </>} />
      <div className="stack">
        <nav className="tabs" aria-label="Job sections">
          {tabs.map((item) => <button key={item} type="button" aria-current={tab === item ? "page" : undefined}
            onClick={() => setTab(item)}>{label(item)}</button>)}
        </nav>
        {tab === "overview" && <Section title="Job overview">
          <Details entries={[
            ["Starting URL", site ? <a key="site" className="text-link" href={site} target="_blank" rel="noopener noreferrer">{data.target_url}</a> : data.target_url],
            ["Current version", data.current_version], ["Rendering", label(data.render_mode ?? "auto")],
            ["Extraction strategy", label(data.extraction_strategy ?? "deterministic")],
            ["Recovery policy", label(data.recovery_mode ?? "disabled")], ["Stored records", data.record_count],
            ["Latest run", data.latest_run_id ? <Link key="run" className="table-link" href={`/executions/${data.latest_run_id}`}>{label(data.latest_run_status ?? "unknown")}</Link> : null],
            ["Last successful run", latestSuccess.data?.items[0]?.finished_at ? time(latestSuccess.data.items[0].finished_at) : "—"],
            ["Security", "Destination policy, robots.txt, distributed rate limits"],
          ]} />
          <div className="actions mt-4">
            <Link href={`/schedules/new?job=${id}`} className="button button-secondary">Create schedule</Link>
            {!data.archived_at && <Action title="Archive job" variant="danger" confirmation="Archive this job and preserve its historical runs and versions."
              invoke={() => api(path, { method: "DELETE" })} onSuccess={() => router.push("/jobs")} />}
          </div>
        </Section>}
        {tab === "configuration" && <Section title="Current configuration"><Result resource={version}>{(snapshot) =>
          <div className="stack"><div className="actions"><Button variant="secondary" onClick={() => {
            void navigator.clipboard.writeText(JSON.stringify(snapshot, null, 2)).then(() => toast.success("Configuration copied"), () => toast.error("Could not copy"));
          }}><Copy size={16} /> Copy JSON</Button></div><Json value={snapshot} /></div>}</Result></Section>}
        {tab === "versions" && <Versions job={data} />}
        {tab === "executions" && <ExecutionList jobId={id} />}
        {tab === "data" && <RecordsExplorer jobId={id} embedded />}
        {tab === "schedules" && <ScheduleList jobId={id} />}
        {tab === "recovery" && <RecoveryList jobId={id} />}
      </div>
    </>;
  }}</Result>;
}

function Versions({ job }: { job: Job }) {
  const time = useTime();
  const [selected, setSelected] = useState<number | null>(null);
  const path = jobPath(job.id);
  const history = useResource<Version[]>(`${path}/versions`);
  return <Section title="Configuration history">
    <Result resource={history}>{(versions) => {
      const current = versions.find((item) => item.version_number === selected) ?? versions[0];
      const prior = versions.find((item) => item.version_number === (current?.version_number ?? 0) - 1);
      const runs = current && `/executions?job=${job.id}&version=${current.version_number}`;
      return current ? <div className="stack">
        <DataTable items={versions} columns={[
          { header: "Version", cell: ({ row }) => <Button variant="ghost" onClick={() => setSelected(row.original.version_number)}>Version {row.original.version_number}</Button> },
          { header: "Reason", cell: ({ row }) => label(String(row.original.recovery_provenance?.kind ?? (row.original.version_number === 1 ? "created" : "manual_update"))) },
          { header: "Created", cell: ({ row }) => time(row.original.created_at) },
          { header: "Active", cell: ({ row }) => row.original.version_number === job.current_version ? <Status value="enabled" /> : "—" },
        ]} />
        <div className="item-card"><h3 className="font-semibold">Version {current.version_number} changes</h3>
          <VersionDiff current={current} previous={prior} />
          <div className="actions">{runs && <Link href={runs} className="button button-secondary"><Play size={15} /> Associated executions</Link>}
            {!job.archived_at && current.version_number !== job.current_version &&
              <Action title="Restore this version" confirmation="Restore these settings by appending a new immutable version. Existing history is preserved."
                invoke={() => api(`${path}/versions/${current.version_number}/restore`, { method: "POST", body: { expected_current_version: job.current_version } })} />}
          </div>
        </div>
      </div> : <Empty title="No versions available" />;
    }}</Result>
  </Section>;
}

function VersionDiff({ current, previous }: { current: Version; previous?: Version }) {
  const fields = (snapshot?: Version) => new Map(((snapshot?.extraction_schema?.fields ?? []) as Schema<"ExtractionField">[]).map((field) => [field.name, field]));
  const before = fields(previous);
  const after = fields(current);
  const rows = [...new Set([...before.keys(), ...after.keys()])].flatMap((name) => {
    const old = before.get(name), next = after.get(name);
    return JSON.stringify(old) !== JSON.stringify(next) ? [{ name, old, next, state: old ? next ? "Changed" : "Removed" : "Added" }] : [];
  });
  const priorSettings = previous?.configuration ?? {};
  const settingValue = (values: Version["configuration"], key: string) =>
    values[key] ?? (key === "extraction_strategy" ? "deterministic" : undefined);
  const settings = [...new Set([...Object.keys(priorSettings), ...Object.keys(current.configuration)])]
    .map((key) => ({
      key,
      previous: settingValue(priorSettings, key),
      current: settingValue(current.configuration, key),
    }))
    .filter((item) => JSON.stringify(item.previous) !== JSON.stringify(item.current));
  return <>
    <DataTable items={rows} empty="No extraction fields changed" columns={[
      { header: "Field", accessorKey: "name" }, { header: "Change", accessorKey: "state" },
      { header: "Previous selector", cell: ({ row }) => <code>{row.original.old?.selector ?? "—"}</code> },
      { header: "New selector", cell: ({ row }) => <code>{row.original.next?.selector ?? "—"}</code> },
    ]} />
    {settings.length > 0 && <DataTable items={settings} columns={[
      { header: "Setting", cell: ({ row }) => label(row.original.key) },
      { header: "Previous value", cell: ({ row }) => <code className="mono">{JSON.stringify(row.original.previous) ?? "—"}</code> },
      { header: "Current value", cell: ({ row }) => <code className="mono">{JSON.stringify(row.original.current) ?? "—"}</code> },
    ]} />}
  </>;
}
