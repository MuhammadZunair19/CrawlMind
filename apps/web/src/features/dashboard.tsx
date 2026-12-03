"use client";

import Link from "next/link";
import {
  Activity, CalendarClock, CheckCircle2, CircleAlert, Database,
  Bell, Fingerprint, GitBranch, ListFilter, ScanSearch, Plus, Sparkles, Target,
} from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useAccount, useTime } from "@/components/providers";
import { DataTable, Empty, Heading, Result, Section, Status, label, useResource } from "@/components/ui";
import type { Schema } from "@/lib/api";

export function Dashboard() {
  const time = useTime();
  const { display_name } = useAccount();
  const overview = useResource<Schema<"Overview">>("/api/v1/dashboard/overview", undefined, 12_000);
  const activity = useResource<Schema<"Activity">>("/api/v1/dashboard/activity", undefined, 12_000);
  const workflows = useResource<Schema<"WorkflowOverview">>("/api/v1/workflow-overview", undefined, 12_000);
  const trends = useResource<Schema<"DailyExecutions">[]>("/api/v1/dashboard/execution-trends", { days: 14 }, 25_000);
  return <>
    <Heading title="Workspace overview" description={`Execution activity and recovery for ${display_name}.`} actions={<>
      <Link href="/ai" className="button button-secondary"><Sparkles size={16} /> Generate schema</Link>
      <Link href="/jobs/new" className="button button-primary"><Plus size={16} /> New scraping job</Link>
    </>} />
    <div className="stack">
      <Result resource={overview}>{(stats) => <div className="stats">
        {([
          ["Scraping jobs", stats.total_jobs, ListFilter],
          ["Successful runs", stats.successful_runs, CheckCircle2],
          ["Failed runs", stats.failed_runs, CircleAlert],
          ["Stored records", stats.records, Database],
          ["Active runs", stats.active_runs, Activity],
          ["Scheduled jobs", stats.scheduled_jobs, CalendarClock],
          ["Pending reviews", stats.pending_recovery_approvals, Fingerprint],
          ["Verified recovery", stats.recovery_success_rate === null ? "—" : `${Math.round(stats.recovery_success_rate * 100)}%`, Target],
        ] as const).map(([name, count, Icon]) => <div className="stat" key={name}>
          <div className="stat-label"><Icon size={17} aria-hidden="true" />{name}</div>
          <strong>{typeof count === "number" ? count.toLocaleString() : count}</strong>
          {count === "—" && <small>No completed attempts</small>}
        </div>)}
      </div>}</Result>
      <div className="chart-grid">
        <Section title="Execution trends" right={<span className="pill">Last 14 days · UTC</span>}>
          <Result resource={trends}>{(data) => data.some((point) => !!(point.succeeded || point.failed || point.other)) ?
            <div className="chart" aria-label="Execution counts by day">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data} margin={{ top: 10, right: 6, bottom: 4, left: -20 }}>
                  <CartesianGrid stroke="var(--border)" vertical={false} />
                  <XAxis dataKey="date" tickFormatter={(value: string) => value.slice(5)} stroke="var(--muted)" tickLine={false} axisLine={false} />
                  <YAxis stroke="var(--muted)" allowDecimals={false} tickLine={false} axisLine={false} />
                  <Tooltip contentStyle={{ background: "var(--panel)", color: "var(--text)", border: "1px solid var(--border)" }} />
                  <Bar dataKey="succeeded" name="Succeeded" stackId="runs" fill="#10b981" isAnimationActive={false} />
                  <Bar dataKey="failed" name="Failed" stackId="runs" fill="#ef6b7b" isAnimationActive={false} />
                  <Bar dataKey="other" name="Other" stackId="runs" fill="#818cf8" radius={[3, 3, 0, 0]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </div> : <Empty title="No executions in this period" description="Run a scraping job to see daily activity." />}</Result>
        </Section>
        <Section title="Run status" right={<Link className="text-link" href="/executions">View executions</Link>}>
          <Result resource={overview}>{({ run_statuses }) => {
            const total = Object.values(run_statuses).reduce((sum, value) => sum + (value ?? 0), 0);
            if (!total) return <Empty title="No run statuses yet" />;
            return <div className="distribution">{Object.entries(run_statuses).sort((a, b) => (b[1] ?? 0) - (a[1] ?? 0)).map(([name, count]) =>
              <div key={name}><div className="distribution-row"><span>{label(name)}</span><strong>{count}</strong></div>
                <progress aria-label={label(name)} value={count} max={total} /></div>)}</div>;
          }}</Result>
        </Section>
      </div>
      <Section title="Workflow automation" right={<Link href="/workflows" className="text-link">View workflows</Link>}>
        <Result resource={workflows}>{(stats) => <div className="workflow-dashboard">
          <div className="workflow-mini-stats">
            <div className="stat"><div className="stat-label"><GitBranch size={17} /> Workflows</div><strong>{stats.total_workflows}</strong><small>{stats.enabled_workflows} enabled</small></div>
            <div className="stat"><div className="stat-label"><Activity size={17} /> Active runs</div><strong>{stats.active_runs}</strong><small>{stats.successful_runs} succeeded · {stats.failed_runs} failed</small></div>
            <div className="stat"><div className="stat-label"><ScanSearch size={17} /> Change events</div><strong>{stats.recent_change_events}</strong><small>Last 7 days</small></div>
            <div className="stat"><div className="stat-label"><Bell size={17} /> Notifications</div><strong>{stats.deliveries.delivered ?? 0}</strong><small>{Object.entries(stats.deliveries).filter(([key]) => key !== "delivered").map(([key, value]) => value + " " + label(key).toLowerCase()).join(" · ") || "Delivered"}</small></div>
          </div>
          <h3>Upcoming workflow schedules</h3>
          {stats.upcoming.length ? <div className="linked-list">{stats.upcoming.map((item) =>
            <Link key={item.id} href={"/workflows/" + item.id}><strong>{item.name}</strong><span>{time(item.next_run_at ?? "")}</span></Link>)}</div>
            : <p>No upcoming workflow schedules.</p>}
        </div>}</Result>
      </Section>
      <Section title="Recent executions" right={<Link href="/executions" className="text-link">Execution history</Link>}>
        <Result resource={activity}>{({ runs }) => <DataTable items={runs} empty="No executions yet" columns={[
          { header: "Job", cell: ({ row }) => <Link className="table-link" href={`/executions/${row.original.id}`}>{row.original.name}</Link> },
          { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
          { header: "Records", accessorKey: "records_extracted" },
          { header: "Submitted", cell: ({ row }) => time(row.original.created_at) },
        ]} />}</Result>
      </Section>
      <div className="two-col">
        <Section title="Upcoming schedules" right={<Link className="text-link" href="/schedules">Schedules</Link>}>
          <Result resource={activity}>{({ upcoming_schedules }) => upcoming_schedules.length ? <div className="linked-list">
            {upcoming_schedules.map((item) => <Link href={`/schedules/${item.id}`} key={item.id}><strong>{item.name}</strong><span>{time(item.next_run_at)}</span></Link>)}
          </div> : <Empty title="No upcoming schedules" />}</Result>
        </Section>
        <Section title="Recent recoveries" right={<Link className="text-link" href="/recovery">Review proposals</Link>}>
          <Result resource={activity}>{({ recoveries }) => recoveries.length ? <div className="linked-list">
            {recoveries.map((item) => <Link href={`/recovery/${item.id}`} key={item.id}><strong>{label(item.failure_category)}</strong><Status value={item.status} /></Link>)}
          </div> : <Empty title="No recovery attempts" />}</Result>
        </Section>
      </div>
      <Section title="Recently updated jobs" right={<Link className="text-link" href="/jobs">All jobs</Link>}>
        <Result resource={activity}>{({ jobs }) => <DataTable items={jobs} empty="No jobs in this workspace" columns={[
          { header: "Job", cell: ({ row }) => <Link href={`/jobs/${row.original.id}`} className="table-link">{row.original.name}</Link> },
          { header: "Website", cell: ({ row }) => <span className="truncate">{row.original.target_url}</span> },
          { header: "Version", accessorKey: "current_version" },
          { header: "Updated", cell: ({ row }) => time(row.original.updated_at) },
        ]} />}</Result>
      </Section>
    </div>
  </>;
}
