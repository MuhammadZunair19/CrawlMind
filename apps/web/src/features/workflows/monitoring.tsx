"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Activity, Bell, Plus, ShieldCheck } from "lucide-react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useState, type FormEvent } from "react";
import { useTime } from "@/components/providers";
import { Action, Button, DataTable, Empty, Failure, Field, Heading, Pagination, Popup, Result, Section, Status, label, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";

const pageSize = 25;

export function Monitoring({ id }: { id?: string }) {
  const router = useRouter();
  const time = useTime();
  const jobs = useResource<Schema<"MonitoredJob">[]>("/api/v1/monitored-jobs");
  const job = jobs.data?.find((item) => item.id === id);
  const [field, setField] = useState("");
  const [kind, setKind] = useState("");
  const [after, setAfter] = useState("");
  const [before, setBefore] = useState("");
  const [page, setPage] = useState(1);
  const [series, setSeries] = useState<{ field: string; record?: string }>({ field: "price" });
  const events = useResource<Schema<"Change">[]>("/api/v1/change-events", {
    job_id: id, field, change_type: kind, after, before, offset: (page - 1) * pageSize, limit: pageSize,
  });
  const observations = useResource<Schema<"ObservationPoint">[]>(`/api/v1/monitored-jobs/${id}/observations`, {
    field: series.field, record_id: series.record,
  }, undefined, !!id && /^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(series.field));
  return <>
    <Heading title={id ? job?.name ?? "Job monitoring" : "Change monitoring"} description="Compare successful observations and inspect detected changes."
      actions={id && <Link className="button button-secondary" href="/monitoring">All monitored jobs</Link>} />
    <div className="stack">
      {id ? <div className="workflow-mini-stats">
        <div className="stat"><span>Last successful check</span><strong>{job?.last_successful_check ? time(job.last_successful_check) : "Awaiting baseline"}</strong></div>
        <div className="stat"><span>Next scheduled check</span><strong>{job?.next_check ? time(job.next_check) : "No scheduled check"}</strong></div>
        <div className="stat"><span>Comparison baseline</span><strong>{job?.baseline_id ? <Link href={`/executions/${job.baseline_id}`} className="text-link">View source run</Link> : "No baseline"}</strong></div>
      </div> : <Section title="Monitored jobs"><Result resource={jobs}>{(data) => <DataTable items={data} empty="No monitored jobs yet" columns={[
        { header: "Scraping job", cell: ({ row }) => <Link className="table-link" href={`/monitoring/${row.original.id}`}>{row.original.name}</Link> },
        { header: "Baseline", cell: ({ row }) => row.original.baseline_id ? <Status value="ready" /> : <Status value="pending" /> },
        { header: "Last successful check", cell: ({ row }) => row.original.last_successful_check ? time(row.original.last_successful_check) : "—" },
        { header: "Next check", cell: ({ row }) => row.original.next_check ? time(row.original.next_check) : "—" },
      ]} />}</Result></Section>}
      {id && <Section title="Numeric observation history" right={<span className="pill"><Activity size={15} /> Stored runs</span>}>
        <div className="workflow-filters">
          <Field label="Numeric field"><input value={series.field} onChange={(event) => setSeries({ ...series, field: event.target.value })} /></Field>
          {series.record && <Button variant="secondary" onClick={() => setSeries({ field: series.field })}>Clear record filter</Button>}
        </div>
        {/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(series.field) && <Result resource={observations}>{(data) => data.length ? <>
          <div className="chart" aria-label={`${series.field} over time`}>
            <ResponsiveContainer width="100%" height="100%"><LineChart data={data.map((entry) => ({
              ...entry, at: Date.parse(entry.observed_at), value: Number(entry.value),
            }))} margin={{ top: 15, right: 25, bottom: 8, left: 8 }}>
              <CartesianGrid stroke="var(--border)" vertical={false} />
              <XAxis dataKey="at" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(value) => new Date(value).toLocaleDateString()} stroke="var(--muted)" />
              <YAxis domain={["auto", "auto"]} stroke="var(--muted)" />
              <Tooltip labelFormatter={(value) => new Date(Number(value)).toLocaleString()} contentStyle={{ background: "var(--panel)", borderColor: "var(--border)" }} />
              <Line dataKey="value" name={series.field} type="linear" stroke="var(--accent)" strokeWidth={2.5} isAnimationActive={false} dot={{ r: 3 }} />
            </LineChart></ResponsiveContainer>
          </div>
          <details className="workflow-observations"><summary>Observation values</summary>
            <DataTable items={data} columns={[
              { header: "Observed", cell: ({ row }) => time(row.original.observed_at) },
              { header: series.field, accessorKey: "value" },
              { header: "Source", cell: ({ row }) => <Link className="table-link" href={`/executions/${row.original.source_run_id}`}>Scraping run</Link> },
            ]} />
          </details>
        </> : <Empty title="No numeric observations for this field" />}</Result>}
      </Section>}
      <Section title="Change events">
        <div className="workflow-filters">
          {!id && !!jobs.data?.length && <Field label="Job"><select value="" onChange={(event) => { if (event.target.value) router.push(`/monitoring/${event.target.value}`); }}>
            <option value="">All jobs</option>{jobs.data.map((entry) => <option key={entry.id} value={entry.id}>{entry.name}</option>)}
          </select></Field>}
          <Field label="Field name"><input value={field} placeholder="All fields" onChange={(event) => { setField(event.target.value); setPage(1); }} /></Field>
          <Field label="Change type"><select value={kind} onChange={(event) => { setKind(event.target.value); setPage(1); }}>
            <option value="">All changes</option>{["added", "modified", "removed"].map((value) => <option key={value} value={value}>{label(value)}</option>)}
          </select></Field>
          <Field label="From"><input type="date" value={after} onChange={(event) => { setAfter(event.target.value); setPage(1); }} /></Field>
          <Field label="Through"><input type="date" value={before} onChange={(event) => { setBefore(event.target.value); setPage(1); }} /></Field>
        </div>
        <Result resource={events}>{(data) => <>
          <DataTable items={data} empty="No changes match these filters" columns={[
            { header: "Record", cell: ({ row }) => <Link className="table-link" href={`/data/${row.original.record_id}`}>{display(row.original.detail.title, row.original.record_id.slice(0, 8))}</Link> },
            { header: "Type", cell: ({ row }) => <Status value={row.original.change_type} /> },
            { header: "Field", cell: ({ row }) => id && row.original.field ? <Button variant="ghost"
              onClick={() => setSeries({ field: row.original.field ?? "price", record: row.original.record_id })}>{row.original.field}</Button> : row.original.field ?? "—" },
            { header: "Previous", cell: ({ row }) => display(row.original.detail.previous_value) },
            { header: "Current", cell: ({ row }) => display(row.original.detail.current_value) },
            { header: "Change", cell: ({ row }) => row.original.detail.percentage_change != null ? `${Number(row.original.detail.percentage_change).toFixed(2)}%` : "—" },
            { header: "Detected", cell: ({ row }) => time(row.original.created_at) },
          ]} />
          <Pagination page={page} onPage={setPage} perPage={pageSize} items={data.length} />
        </>}</Result>
      </Section>
      {id && <><Rules jobId={id} /><Deliveries jobId={id} /></>}
    </div>
  </>;
}

function display(value: unknown, fallback = "—") {
  if (value == null) return fallback;
  return (typeof value === "object" ? JSON.stringify(value) : String(value)).slice(0, 180);
}

type RuleInput = Schema<"RuleUpdate">;
const comparisons = ["any", "string", "absolute_increase", "absolute_decrease", "percentage_increase",
  "percentage_decrease", "available", "unavailable", "added", "removed"] as const;

function Rules({ jobId }: { jobId: string }) {
  const [active, setActive] = useState<Schema<"MonitoringRuleView"> | "new" | null>(null);
  const data = useResource<Schema<"MonitoringRuleView">[]>("/api/v1/monitoring-rules", { job_id: jobId, limit: 100 });
  return <Section title="Monitoring rules" right={<Button variant="secondary" onClick={() => setActive("new")}><Plus size={16} /> Add rule</Button>}>
    <Result resource={data}>{(items) => <DataTable items={items} empty="No rules for this job" columns={[
      { header: "Field", cell: ({ row }) => row.original.rule.field ?? "All fields" },
      { header: "Comparison", cell: ({ row }) => label(row.original.rule.comparison) },
      { header: "Threshold", cell: ({ row }) => row.original.rule.threshold },
      { header: "Status", cell: ({ row }) => <Status value={row.original.enabled ? "enabled" : "disabled"} /> },
      { header: "Actions", cell: ({ row }) => <div className="actions">
        <Button variant="ghost" onClick={() => setActive(row.original)}>Edit</Button>
        <Action title="Remove" confirmation="Remove this monitoring rule?" invoke={() => api(`/api/v1/monitoring-rules/${row.original.id}`, { method: "DELETE" })} />
      </div> },
    ]} />}</Result>
    {active && <Popup open onOpenChange={(value) => { if (!value) setActive(null); }} title={active === "new" ? "Add monitoring rule" : "Edit monitoring rule"}>
      <RuleForm jobId={jobId} existing={active === "new" ? undefined : active} close={() => setActive(null)} />
    </Popup>}
  </Section>;
}

function RuleForm({ jobId, existing, close }: { jobId: string; existing?: Schema<"MonitoringRuleView">; close: () => void }) {
  const cache = useQueryClient();
  const [rule, setRule] = useState<RuleInput>(existing ? { ...existing.rule, enabled: existing.enabled } : {
    field: "price", comparison: "percentage_decrease", threshold: 10, enabled: true,
  });
  const save = useMutation({
    mutationFn: () => api(existing ? `/api/v1/monitoring-rules/${existing.id}` : "/api/v1/monitoring-rules", {
      method: existing ? "PATCH" : "POST", body: existing ? rule : { ...rule, job_id: jobId },
    }),
    onSuccess() { void cache.invalidateQueries({ queryKey: ["/api/v1/monitoring-rules"] }); close(); },
  });
  return <form className="form-stack" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
    {save.error && <Failure error={save.error} />}
    <Field label="Field"><input value={rule.field ?? ""} onChange={(event) => setRule({ ...rule, field: event.target.value || null })} /></Field>
    <Field label="Comparison"><select value={rule.comparison} onChange={(event) => setRule({ ...rule, comparison: event.target.value as RuleInput["comparison"] })}>
      {comparisons.map((value) => <option key={value} value={value}>{label(value)}</option>)}
    </select></Field>
    <Field label="Threshold"><input type="number" min={0} step="any" value={rule.threshold} onChange={(event) => setRule({ ...rule, threshold: Number(event.target.value) })} /></Field>
    <Field label="Currency field" hint="Optional field used to ensure price comparisons use the same currency."><input value={rule.currency_field ?? ""}
      onChange={(event) => setRule({ ...rule, currency_field: event.target.value || null })} /></Field>
    <Field label="Unit field"><input value={rule.unit_field ?? ""} onChange={(event) => setRule({ ...rule, unit_field: event.target.value || null })} /></Field>
    <label className="workflow-check"><input type="checkbox" checked={rule.enabled} onChange={(event) => setRule({ ...rule, enabled: event.target.checked })} /> Enabled</label>
    <Button type="submit" disabled={save.isPending}>Save rule</Button>
  </form>;
}

export function Notifications() {
  const channels = useResource<Schema<"Channel">[]>("/api/v1/notification-channels", { limit: 100 });
  const [edit, setEdit] = useState<"new" | Schema<"Channel"> | null>(null);
  return <>
    <Heading title="Notifications" description="Manage delivery channels and inspect workflow notifications." actions={
      <Button onClick={() => setEdit("new")}><Plus size={16} /> Add channel</Button>
    } />
    <div className="stack">
      <Section title="Notification channels" right={<span className="pill"><ShieldCheck size={15} /> Encrypted credentials</span>}>
        <Result resource={channels}>{(data) => data.length ? <DataTable items={data} columns={[
          { header: "Channel", accessorKey: "name" },
          { header: "Provider", cell: ({ row }) => providerNames[row.original.channel_type as Provider] ?? row.original.channel_type },
          { header: "Status", cell: ({ row }) => <Status value={row.original.enabled ? "enabled" : "disabled"} /> },
          { header: "Actions", cell: ({ row }) => {
            const channel = row.original;
            const path = `/api/v1/notification-channels/${channel.id}`;
            return <div className="actions">
              <Button variant="ghost" onClick={() => setEdit(channel)}>Edit</Button>
              <Action title="Send test" disabled={!channel.enabled} confirmation={`Send a test message through ${channel.name}?`}
                invoke={() => api(`${path}/test`, { method: "POST" })} successMessage="Test delivery requested" />
              <Action title="Archive" confirmation="Archive this channel and remove its stored credentials?"
                invoke={() => api(path, { method: "DELETE" })} />
            </div>;
          } },
        ]} /> : <Empty title="No custom channels" description="Workflows can deliver to built-in in-app history without a channel." />}</Result>
      </Section>
      <Deliveries />
    </div>
    {edit && <Popup open onOpenChange={(open) => { if (!open) setEdit(null); }} title={edit === "new" ? "Add notification channel" : "Edit notification channel"}>
      <ChannelForm existing={edit === "new" ? undefined : edit} close={() => setEdit(null)} />
    </Popup>}
  </>;
}

type Provider = Schema<"ChannelInput">["channel_type"];
const providerNames: Record<Provider, string> = { in_app: "In-app", discord: "Discord", telegram: "Telegram", smtp: "SMTP email", webhook: "HTTPS webhook" };
const fields: Record<Provider, { name: string; label: string; type?: string; optional?: boolean }[]> = {
  in_app: [],
  discord: [{ name: "webhook_url", label: "Discord webhook URL", type: "password" }],
  telegram: [{ name: "token", label: "Bot token", type: "password" }, { name: "chat_id", label: "Chat ID" }],
  smtp: [{ name: "host", label: "SMTP host" }, { name: "sender", label: "Sender address", type: "email" },
    { name: "recipient", label: "Recipient address", type: "email" }, { name: "username", label: "Username", optional: true },
    { name: "password", label: "Password", type: "password", optional: true }],
  webhook: [{ name: "url", label: "Approved HTTPS URL", type: "password" }, { name: "bearer", label: "Bearer token", type: "password", optional: true }],
};

function ChannelForm({ existing, close }: { existing?: Schema<"Channel">; close: () => void }) {
  const cache = useQueryClient();
  const [name, setName] = useState(existing?.name ?? "");
  const [provider, setProvider] = useState<Provider>((existing?.channel_type as Provider) ?? "in_app");
  const [enabled, setEnabled] = useState(existing?.enabled ?? true);
  const [replace, setReplace] = useState(!existing);
  const mutation = useMutation({
    mutationFn: (body: Schema<"ChannelInput">) => api(existing ? `/api/v1/notification-channels/${existing.id}` : "/api/v1/notification-channels",
      { method: existing ? "PATCH" : "POST", body }),
    onSuccess() { void cache.invalidateQueries({ queryKey: ["/api/v1/notification-channels"] }); close(); },
  });
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const configs = Object.fromEntries(fields[provider].map(({ name }) => [name, String(data.get(name) ?? "").trim()]).filter(([, value]) => value !== ""));
    mutation.mutate({ name, channel_type: provider, enabled, configuration: replace && provider !== "in_app" ? configs : null });
  }
  return <form className="form-stack" onSubmit={save}>
    {mutation.error && <Failure error={mutation.error} />}
    <Field label="Channel name"><input required value={name} maxLength={200} onChange={(event) => setName(event.target.value)} /></Field>
    <Field label="Provider"><select disabled={!!existing} value={provider} onChange={(event) => setProvider(event.target.value as Provider)}>
      {Object.entries(providerNames).map(([key, value]) => <option key={key} value={key}>{value}</option>)}
    </select></Field>
    {existing && provider !== "in_app" && <label className="workflow-check"><input type="checkbox" checked={replace} onChange={(event) => setReplace(event.target.checked)} /> Replace stored configuration</label>}
    {replace && fields[provider].map((field) => <Field label={field.label} key={`${provider}-${field.name}`}>
      <input name={field.name} type={field.type ?? "text"} required={!field.optional} autoComplete="off" />
    </Field>)}
    {provider === "smtp" && <p>SMTP uses implicit TLS on port 465.</p>}
    <label className="workflow-check"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> Enabled</label>
    <Button type="submit" disabled={mutation.isPending}>Save channel</Button>
  </form>;
}

function Deliveries({ jobId }: { jobId?: string }) {
  const time = useTime();
  const [page, setPage] = useState(1);
  const [status, setStatus] = useState("");
  const items = useResource<Schema<"Delivery">[]>("/api/v1/notification-deliveries", {
    job_id: jobId, limit: pageSize, offset: (page - 1) * pageSize, status,
  }, (data) => data.some((entry) => ["pending", "sending", "retrying"].includes(entry.status)));
  return <Section title="Delivery history" right={<select aria-label="Delivery status" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }}>
    <option value="">All statuses</option>{["pending", "sending", "retrying", "delivered", "failed", "cancelled", "outcome_unknown"].map((entry) =>
      <option value={entry} key={entry}>{label(entry)}</option>)}
  </select>}>
    <Result resource={items}>{(data) => <>
      <DataTable items={data} empty="No deliveries match" columns={[
        { header: "Notification", cell: ({ row }) => <div className="workflow-table-name"><Bell size={16} /><p>{row.original.message}</p></div> },
        { header: "Provider", cell: ({ row }) => providerNames[row.original.provider as Provider] ?? row.original.provider },
        { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
        { header: "Attempts", accessorKey: "attempt_count" },
        { header: "Reason", cell: ({ row }) => row.original.error_code ? label(row.original.error_code) : "—" },
        { header: "Created", cell: ({ row }) => time(row.original.created_at) },
      ]} />
      <Pagination page={page} onPage={setPage} perPage={pageSize} items={data.length} />
    </>}</Result>
  </Section>;
}
