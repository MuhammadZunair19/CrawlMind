import { notFound, redirect } from "next/navigation";
import Link from "next/link";
import { Dashboard } from "@/features/dashboard";
import { EditJob, JobDetails, JobList, NewJob } from "@/features/jobs";
import { ExecutionList, RunDetails } from "@/features/executions";
import { ScheduleDetails, ScheduleForm, ScheduleList } from "@/features/schedules";
import { RecordDetails, RecordsExplorer } from "@/features/records";
import { AIPlayground } from "@/features/ai";
import { RecoveryDetails, RecoveryList } from "@/features/recovery";
import { DeadLetterDetails, DeadLetterList, Infrastructure } from "@/features/operations";
import { Accounts, AuditTrail, Preferences, Profile, SecuritySettings } from "@/features/settings";
import { WorkflowEditor } from "@/features/workflows/editor";
import { WorkflowDetails, WorkflowList, WorkflowRun, WorkflowTemplates } from "@/features/workflows/pages";
import { Monitoring, Notifications } from "@/features/workflows/monitoring";
import { requireUser } from "@/lib/session";

type Search = Record<string, string | string[] | undefined>;
const uuid = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;
const identifier = (value: unknown): string | undefined => typeof value === "string" && uuid.test(value) ? value : undefined;
const parameter = (value: unknown): string | undefined => typeof value === "string" ? value : undefined;

export default async function DashboardPage({ params, searchParams }: {
  params: Promise<{ section: string[] }>; searchParams: Promise<Search>;
}) {
  const user = await requireUser();
  const [parts, query] = await Promise.all([params.then((entry) => entry.section), searchParams]);
  const [area, segment, extra] = parts;
  const id = identifier(segment);
  const name = parts.join("/");
  if ((name === "infrastructure" || name.startsWith("settings/admin/")) && user.role !== "admin") {
    return <section className="panel form-stack"><h1 className="text-2xl font-semibold">Administrator access required</h1>
      <p>Your account does not have access to this page.</p><Link className="text-link" href="/dashboard">Back to overview</Link></section>;
  }
  switch (name) {
    case "dashboard": return <Dashboard />;
    case "workflows": return <WorkflowList />;
    case "workflows/new": return <WorkflowEditor />;
    case "workflow-templates": return <WorkflowTemplates />;
    case "monitoring": return <Monitoring />;
    case "notifications": return <Notifications />;
    case "jobs": return <JobList />;
    case "jobs/new": return <NewJob proposalId={identifier(query.proposal)} />;
    case "executions": return <ExecutionList initialJobId={identifier(query.job)} version={parameter(query.version)} />;
    case "schedules": return <ScheduleList />;
    case "schedules/new": return <ScheduleForm jobId={identifier(query.job)} />;
    case "data": return <RecordsExplorer initialJobId={identifier(query.job)} />;
    case "ai": return <AIPlayground />;
    case "recovery": return <RecoveryList />;
    case "dead-letters": return <DeadLetterList />;
    case "infrastructure": return <Infrastructure />;
    case "settings": redirect("/settings/profile");
    case "settings/profile": return <Profile />;
    case "settings/security": return <SecuritySettings />;
    case "settings/preferences": return <Preferences />;
    case "settings/admin/users": return <Accounts />;
    case "settings/admin/audit": return <AuditTrail />;
  }
  if (id && parts.length === 2) {
    switch (area) {
      case "workflows": return <WorkflowDetails key={id} id={id} />;
      case "workflow-runs": return <WorkflowRun key={id} id={id} />;
      case "monitoring": return <Monitoring key={id} id={id} />;
      case "jobs": return <JobDetails id={id} initialTab={parameter(query.tab)} />;
      case "executions": return <RunDetails id={id} />;
      case "schedules": return <ScheduleDetails id={id} />;
      case "data": return <RecordDetails id={id} />;
      case "recovery": return <RecoveryDetails id={id} />;
      case "dead-letters": return <DeadLetterDetails id={id} />;
    }
  }
  if (area === "jobs" && id && extra === "edit" && parts.length === 3) return <EditJob id={id} />;
  if (area === "workflows" && id && parts.length === 3) {
    if (extra === "edit") return <WorkflowEditor id={id} />;
    if (extra === "runs") return <WorkflowDetails key={id} id={id} showRuns />;
  }
  notFound();
}
