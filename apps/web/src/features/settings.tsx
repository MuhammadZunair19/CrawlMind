"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";
import { useAccount, useTime } from "@/components/providers";
import { Action, Button, DataTable, Failure, Field, Heading, Pagination, Result, Section, Status, label, useResource } from "@/components/ui";
import { api, type Schema } from "@/lib/api";
import { Details, PAGE_SIZE } from "./shared";

function SettingsNav() {
  const user = useAccount();
  const current = usePathname();
  const pages = [
    ["/settings/profile", "Profile"], ["/settings/security", "Security"], ["/settings/preferences", "Preferences"],
    ...(user.role === "admin" ? [["/settings/admin/users", "Accounts"], ["/settings/admin/audit", "Audit records"]] : []),
  ];
  return <nav className="tabs mb-4" aria-label="Settings sections">{pages.map(([href, title]) =>
    <Link key={href} href={href} aria-current={current === href ? "page" : undefined}>{title}</Link>)}</nav>;
}

export function Profile() {
  const user = useAccount();
  const time = useTime();
  const router = useRouter();
  const [name, setName] = useState(user.display_name);
  const save = useMutation({
    mutationFn: () => api("/api/v1/auth/me", { method: "PATCH", body: { display_name: name.trim() } }),
    onSuccess() { toast.success("Profile updated"); router.refresh(); },
  });
  return <>
    <Heading title="Account settings" description="Update the name displayed in your workspace." /><SettingsNav />
    <Section title="Profile">
      <form className="form-stack" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
        <Details entries={[["Email", user.email], ["Created", time(user.created_at)], ["Role", label(user.role)]]} />
        <Field label="Display name"><input value={name} onChange={(event) => setName(event.target.value)} required maxLength={100} /></Field>
        {save.error && <Failure error={save.error} />}
        <div className="actions"><Button type="submit" disabled={save.isPending}>Save profile</Button></div>
      </form>
    </Section>
  </>;
}

export function Preferences() {
  const user = useAccount();
  const router = useRouter();
  const [theme, setTheme] = useState(user.theme);
  const [timezone, setTimezone] = useState(user.timezone);
  const save = useMutation({
    mutationFn: () => api("/api/v1/auth/me", { method: "PATCH", body: { theme, timezone } }),
    onSuccess() { toast.success("Preferences saved"); router.refresh(); },
  });
  return <>
    <Heading title="Display preferences" description="Choose the theme and the timezone used for displayed timestamps." /><SettingsNav />
    <Section title="Preferences">
      <form className="form-stack" onSubmit={(event) => { event.preventDefault(); save.mutate(); }}>
        <div className="form-grid">
          <Field label="Theme"><select value={theme} onChange={(event) => setTheme(event.target.value as typeof theme)}>
            <option value="system">Use device setting</option><option value="light">Light</option><option value="dark">Dark</option>
          </select></Field>
          <Field label="Timezone" hint="IANA identifier, such as UTC or Asia/Karachi"><input maxLength={100} value={timezone} onChange={(event) => setTimezone(event.target.value)} required /></Field>
        </div>
        {save.error && <Failure error={save.error} />}
        <div className="actions"><Button type="submit" disabled={save.isPending}>Save preferences</Button></div>
      </form>
    </Section>
  </>;
}

export function SecuritySettings() {
  const time = useTime();
  const cache = useQueryClient();
  const [old, setOld] = useState("");
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const options = useResource<Schema<"AuthenticationOptions">>("/api/v1/auth/options");
  const sessions = useResource<Schema<"SessionView">[]>("/api/v1/auth/sessions");
  const change = useMutation({
    mutationFn: () => {
      if (password !== confirm) throw new Error("Passwords do not match");
      return api("/api/v1/auth/change-password", { method: "POST", body: { current_password: old, new_password: password } });
    },
    onSuccess() {
      setOld(""); setPassword(""); setConfirm(""); toast.success("Password updated and other sessions revoked");
      void cache.invalidateQueries({ queryKey: ["/api/v1/auth/sessions"] });
    },
  });
  function signedOut() {
    cache.clear();
    // A full navigation discards private Next router and query state.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/login");
  }
  return <>
    <Heading title="Security" description="Change your password and review active browser sessions." /><SettingsNav />
    <div className="stack">
      <Section title="Change password">
        <form className="form-stack" onSubmit={(event) => { event.preventDefault(); change.mutate(); }}>
          <div className="form-grid">
            <Field label="Current password"><input type="password" autoComplete="current-password" required value={old} onChange={(event) => setOld(event.target.value)} maxLength={256} /></Field>
            <Field label="New password"><input type="password" autoComplete="new-password" required minLength={options.data?.minimum_password_length ?? 12} maxLength={256} value={password} onChange={(event) => setPassword(event.target.value)} /></Field>
            <Field label="Confirm new password"><input type="password" autoComplete="new-password" required maxLength={256} value={confirm} onChange={(event) => setConfirm(event.target.value)} /></Field>
          </div>
          {change.error && <Failure error={change.error} />}<div className="actions"><Button type="submit" disabled={change.isPending}>Change password</Button></div>
        </form>
      </Section>
      <Section title="Browser sessions" right={<Action title="Sign out all sessions" variant="danger" confirmation="End every active session for your account, including this one."
        invoke={() => api("/api/v1/auth/logout-all", { method: "POST" })} onSuccess={signedOut} />}>
        <Result resource={sessions}>{(items) => <DataTable items={items} empty="No sessions to display" columns={[
          { header: "Session", cell: ({ row }) => row.original.current ? "This browser" : row.original.id.slice(0, 8) },
          { header: "Last seen", cell: ({ row }) => time(row.original.last_seen_at) },
          { header: "Expires", cell: ({ row }) => time(row.original.expires_at) },
          { header: "Status", cell: ({ row }) => <Status value={row.original.revoked_at ? "revoked" : "enabled"} /> },
          { header: "Actions", cell: ({ row }) => row.original.revoked_at ? "—" : <Action title="Revoke session" confirmation="End this browser session."
            invoke={() => api(`/api/v1/auth/sessions/${row.original.id}`, { method: "DELETE" })}
            onSuccess={row.original.current ? signedOut : undefined} /> },
        ]} />}</Result>
      </Section>
    </div>
  </>;
}

export function Accounts() {
  const time = useTime();
  const [page, setPage] = useState(1);
  const users = useResource<Schema<"UserPage">>("/api/v1/admin/users", { page, page_size: PAGE_SIZE });
  return <>
    <Heading title="Account administration" description="Manage account activation and workspace roles." /><SettingsNav />
    <Section title="Accounts">
      <Result resource={users}>{(result) => <>
        <DataTable items={result.items} columns={[
          { header: "Name", accessorKey: "display_name" }, { header: "Email", accessorKey: "email" },
          { header: "Role", cell: ({ row }) => label(row.original.role) },
          { header: "Status", cell: ({ row }) => <Status value={row.original.is_active ? "enabled" : "disabled"} /> },
          { header: "Last login", cell: ({ row }) => time(row.original.last_login_at) },
          { header: "Actions", cell: ({ row }) => <div className="actions">
            <Action title={row.original.is_active ? "Deactivate" : "Activate"} confirmation="Change account access and revoke its existing sessions."
              invoke={() => api(`/api/v1/admin/users/${row.original.id}`, { method: "PATCH", body: { is_active: !row.original.is_active } })} />
            <Action title={row.original.role === "admin" ? "Remove admin" : "Make administrator"} confirmation="Change this account’s privileges and revoke existing sessions."
              invoke={() => api(`/api/v1/admin/users/${row.original.id}`, { method: "PATCH", body: { role: row.original.role === "admin" ? "user" : "admin" } })} />
          </div> },
        ]} />
        <Pagination page={page} onPage={setPage} total={result.total} perPage={PAGE_SIZE} items={result.items.length} />
      </>}</Result>
    </Section>
  </>;
}

export function AuditTrail() {
  const time = useTime();
  const [page, setPage] = useState(1);
  const audit = useResource<Schema<"AuditPage">>("/api/v1/admin/audit", { page, page_size: PAGE_SIZE });
  return <>
    <Heading title="Security audit trail" description="Review account, authentication, and privileged operation events." /><SettingsNav />
    <Section title="Security events"><Result resource={audit}>{(result) => <>
      <DataTable items={result.items} columns={[
        { header: "Action", cell: ({ row }) => label(row.original.action.replaceAll(".", " · ")) },
        { header: "Actor", cell: ({ row }) => row.original.actor_user_id ?? "Operator or anonymous" },
        { header: "Resource", cell: ({ row }) => `${row.original.resource_type} ${row.original.resource_id ?? ""}` },
        { header: "Outcome", cell: ({ row }) => <Status value={row.original.outcome} /> },
        { header: "Timestamp", cell: ({ row }) => time(row.original.created_at) },
        { header: "Correlation", cell: ({ row }) => row.original.correlation_id ?? "—" },
      ]} />
      <Pagination page={page} onPage={setPage} total={result.total} perPage={PAGE_SIZE} items={result.items.length} />
    </>}</Result></Section>
  </>;
}
