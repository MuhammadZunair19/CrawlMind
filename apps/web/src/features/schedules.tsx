"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Plus } from "lucide-react";
import { useState } from "react";
import { useAccount, useTime } from "@/components/providers";
import { Action, Button, DataTable, Failure, Field, Heading, Pagination, Result, Section, Status, label, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";
import { Details, JobLink, JobSelect, PAGE_SIZE, useJobs } from "./shared";

const presets = [
  ["Every 15 minutes", "*/15 * * * *"], ["Every hour", "0 * * * *"], ["Every six hours", "0 */6 * * *"],
  ["Daily", "0 9 * * *"], ["Weekly", "0 9 * * 1"],
] as const;
type Schedule = Schema<"ScheduleResponse">;

export function ScheduleList({ jobId }: { jobId?: string }) {
  const format = useTime();
  const [page, setPage] = useState(1);
  const [job, setJob] = useState(jobId ?? "");
  const jobs = useJobs();
  const names = new Map(jobs.data?.items.map((item) => [item.id, item.name]));
  const schedules = useResource<Schema<"SchedulePage">>("/api/v1/schedules", { job_id: job, page, page_size: PAGE_SIZE });
  const create = <Link className="button button-primary" href={jobId ? `/schedules/new?job=${jobId}` : "/schedules/new"}><Plus size={16} /> New schedule</Link>;
  return <>
    {!jobId && <Heading title="Schedules" description="Manage recurring jobs and inspect each scheduled occurrence." actions={create} />}
    <Section title="Recurring jobs" right={jobId ? create : undefined}>
      {!jobId && <div className="filter-bar"><JobSelect value={job} onChange={(value) => { setJob(value); setPage(1); }} /></div>}
      <Result resource={schedules}>{(data) => <>
        <DataTable items={data.items} empty="No schedules match this job" columns={[
          { header: "Name", cell: ({ row }) => <Link className="table-link" href={`/schedules/${row.original.id}`}>{row.original.name}</Link> },
          { header: "Job", cell: ({ row }) => <JobLink id={row.original.job_id} name={names.get(row.original.job_id)} /> },
          { header: "Cron", cell: ({ row }) => <code>{row.original.cron_expression}</code> },
          { header: "Status", cell: ({ row }) => <Status value={row.original.enabled ? "enabled" : "disabled"} /> },
          { header: "Next run", cell: ({ row }) => row.original.enabled ? format(row.original.next_run_at) : "—" },
          { header: "Timezone", accessorKey: "timezone" },
        ]} />
        <Pagination page={page} onPage={setPage} total={data.total} perPage={PAGE_SIZE} items={data.items.length} />
      </>}</Result>
    </Section>
  </>;
}

export function ScheduleForm({ jobId, schedule }: { jobId?: string; schedule?: Schedule }) {
  const router = useRouter();
  const cache = useQueryClient();
  const time = useTime();
  const account = useAccount();
  const [job, setJob] = useState(schedule?.job_id ?? jobId ?? "");
  const [name, setName] = useState(schedule?.name ?? "");
  const [cron, setCron] = useState(schedule?.cron_expression ?? "0 * * * *");
  const [zone, setZone] = useState(schedule?.timezone ?? account.timezone);
  const [overlap, setOverlap] = useState("skip");
  const [misfire, setMisfire] = useState(schedule?.misfire_policy ?? "skip");
  const [grace, setGrace] = useState(schedule?.misfire_grace_seconds ?? 300);
  const [enabled, setEnabled] = useState(true);
  const preview = useMutation({ mutationFn: () => api<Schema<"SchedulePreviewResponse">>("/api/v1/schedules/preview", {
    method: "POST", body: { cron_expression: cron, timezone: zone },
  }) });
  const save = useMutation({
    mutationFn: () => api<Schedule>(schedule ? `/api/v1/schedules/${schedule.id}` : "/api/v1/schedules", {
      method: schedule ? "PATCH" : "POST",
      body: {
        name, cron_expression: cron, timezone: zone, overlap_policy: overlap, misfire_policy: misfire, misfire_grace_seconds: grace,
        ...(!schedule && { job_id: job, enabled }),
      },
    }),
    onSuccess: (data) => { void cache.invalidateQueries(); router.push(`/schedules/${data.id}`); },
  });
  const presetLabel = presets.find(([, expression]) => expression === cron)?.[0];
  return <>
    {!schedule && <Heading title="New schedule" description="Set an execution cadence using five-field cron and an IANA timezone." />}
    <Section title={schedule ? "Edit schedule" : "Schedule configuration"}>
      <form className="form-stack" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
        <div className="form-grid">
          {!schedule && <JobSelect value={job} onChange={setJob} optional={false} />}
          <Field label="Schedule name"><input required maxLength={200} value={name} onChange={(event) => setName(event.target.value)} /></Field>
          <Field label="Cron preset"><select value={presetLabel ? cron : ""} onChange={(event) => { if (event.target.value) setCron(event.target.value); preview.reset(); }}>
            <option value="">Custom expression</option>{presets.map(([title, value]) => <option key={value} value={value}>{title}</option>)}
          </select></Field>
          <Field label="Cron expression" hint={presetLabel ? `${presetLabel} in the schedule timezone` : "Minute, hour, day of month, month, day of week"}>
            <input className="mono" required minLength={5} maxLength={100} value={cron} onChange={(event) => { setCron(event.target.value); preview.reset(); }} /></Field>
          <Field label="Timezone"><input required maxLength={100} value={zone} placeholder="Asia/Karachi" onChange={(event) => { setZone(event.target.value); preview.reset(); }} /></Field>
          <Field label="Overlap policy"><select value={overlap} onChange={(event) => setOverlap(event.target.value)}><option value="skip">Skip while job is active</option></select></Field>
          <Field label="Misfire policy"><select value={misfire} onChange={(event) => setMisfire(event.target.value)}>
            <option value="skip">Skip late occurrences</option><option value="coalesce">Coalesce missed occurrences</option>
          </select></Field>
          <Field label="Grace period (seconds)"><input type="number" required min={0} max={86400} value={grace} onChange={(event) => setGrace(Number(event.target.value))} /></Field>
          {!schedule && <label className="checkbox"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> Start enabled</label>}
        </div>
        {(save.error || preview.error) && <Failure error={(save.error || preview.error)!} />}
        {preview.data && <p role="status" className="notice">Next run {time(preview.data.next_run_at)}. Following run {time(preview.data.following_run_at)}.</p>}
        <div className="actions">
          <Button variant="secondary" disabled={preview.isPending} onClick={() => preview.mutate()}>Preview next run</Button>
          <Button type="submit" disabled={save.isPending}>{save.isPending ? "Saving…" : schedule ? "Save schedule" : "Create schedule"}</Button>
        </div>
      </form>
    </Section>
  </>;
}

export function ScheduleDetails({ id }: { id: string }) {
  const time = useTime();
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState(false);
  const router = useRouter();
  const path = `/api/v1/schedules/${id}`;
  const item = useResource<Schedule>(path, undefined, 20_000);
  const history = useResource<Schema<"OccurrencePage">>(`${path}/occurrences`, { page, page_size: PAGE_SIZE }, 20_000);
  return <Result resource={item}>{(data) => <>
    <Heading title={data.name} description="Schedule details and occurrence history." actions={<>
      <Action title="Trigger now" variant="primary" successMessage="Scheduled run submitted" disabled={!data.enabled} invoke={() => api(`${path}/trigger`, { method: "POST" })} />
      <Action title={data.enabled ? "Disable" : "Enable"} invoke={() => api(`${path}/${data.enabled ? "disable" : "enable"}`, { method: "POST" })} />
      <Button variant="secondary" onClick={() => setEditing(!editing)}>{editing ? "Close editor" : "Edit schedule"}</Button>
      <Action title="Archive" variant="danger" confirmation="Archive this schedule and preserve its occurrence history."
        invoke={() => api(path, { method: "DELETE" })} onSuccess={() => router.push("/schedules")} />
    </>} />
    <div className="stack">
      <Section title="Schedule" right={<Status value={data.enabled ? "enabled" : "disabled"} />}>
        <Details entries={[
          ["Job", <JobLink key="job" id={data.job_id} />], ["Cron expression", <code key="cron">{data.cron_expression}</code>],
          ["Schedule timezone", data.timezone], ["Next execution", data.enabled ? time(data.next_run_at) : "—"],
          ["Last execution", time(data.last_run_at)], ["Overlap policy", label(data.overlap_policy)], ["Misfire policy", label(data.misfire_policy)],
        ]} />
      </Section>
      {editing && <ScheduleForm schedule={data} />}
      <Section title="Occurrence history"><Result resource={history}>{(result) => <>
        <DataTable items={result.items} empty="No occurrences recorded yet" columns={[
          { header: "Scheduled for", cell: ({ row }) => time(row.original.scheduled_for) },
          { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
          { header: "Reason", cell: ({ row }) => row.original.reason ?? "—" },
          { header: "Execution", cell: ({ row }) => row.original.run_id ? <Link className="table-link" href={`/executions/${row.original.run_id}`}>View run</Link> : "—" },
        ]} /><Pagination page={page} onPage={setPage} total={result.total} perPage={PAGE_SIZE} items={result.items.length} />
      </>}</Result></Section>
    </div>
  </>}</Result>;
}
