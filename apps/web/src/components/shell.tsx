"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type ReactNode } from "react";
import {
  Activity, AlertTriangle, Bell, Boxes, GitBranch, ScanSearch, CalendarClock, ChevronDown, Database, Fingerprint, Gauge,
  LayoutDashboard, ListFilter, LogOut, Menu, Moon, PanelLeftClose, PanelLeftOpen,
  Search, Server, Settings, ShieldCheck, Sparkles, Sun, Users,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useAccount } from "./providers";
import { Button, Popup } from "./ui";

const navigation = [
  { group: "Workspace", links: [
    { href: "/dashboard", title: "Overview", icon: LayoutDashboard },
    { href: "/jobs", title: "Scraping jobs", icon: ListFilter },
    { href: "/executions", title: "Executions", icon: Activity },
    { href: "/schedules", title: "Schedules", icon: CalendarClock },
    { href: "/data", title: "Data explorer", icon: Database },
  ] },
  { group: "Automation", links: [
    { href: "/workflows", title: "Workflows", icon: GitBranch },
    { href: "/workflow-templates", title: "Templates", icon: Boxes },
    { href: "/monitoring", title: "Monitoring", icon: ScanSearch },
    { href: "/notifications", title: "Notifications", icon: Bell },
  ] },
  { group: "Operations", links: [
    { href: "/ai", title: "AI playground", icon: Sparkles },
    { href: "/recovery", title: "Recovery center", icon: Fingerprint },
    { href: "/dead-letters", title: "Dead letters", icon: AlertTriangle },
  ] },
  { group: "Administration", admin: true, links: [
    { href: "/infrastructure", title: "Infrastructure", icon: Server },
    { href: "/settings/admin/users", title: "Accounts", icon: Users },
    { href: "/settings/admin/audit", title: "Audit trail", icon: ShieldCheck },
  ] },
  { group: "Account", links: [{ href: "/settings/profile", title: "Settings", icon: Settings }] },
];

export function Brand({ compact = false }: { compact?: boolean }) {
  return <span className="brand"><svg viewBox="0 0 36 36" width="34" height="34" aria-hidden="true">
    <rect width="36" height="36" rx="9" fill="#10b981" />
    <path d="M8 14.5 18 9l10 5.5L18 20zM8 20l10 5.5L28 20M8 25.5l10 5.5 10-5.5" transform="translate(0 -2)" stroke="#09271e" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" fill="none" />
  </svg>{!compact && <span>CrawlMind</span>}</span>;
}

export function Shell({ children }: { children: ReactNode }) {
  const actor = useAccount();
  const cache = useQueryClient();
  const router = useRouter();
  const pathname = usePathname();
  const [collapsed, setCollapsed] = useState(false);
  const [drawer, setDrawer] = useState(false);
  const [command, setCommand] = useState(false);
  const [search, setSearch] = useState("");
  const theme = actor.theme;
  const visible = navigation.filter((group) => !group.admin || actor.role === "admin");
  const links = visible.flatMap((group) => group.links);
  const current = links.find((entry) => (entry.href === "/workflows" && pathname.startsWith("/workflow-runs/")) || pathname === entry.href || pathname.startsWith(`${entry.href}/`)) ??
    (pathname.startsWith("/settings") ? links.find((entry) => entry.title === "Settings") : undefined);

  useEffect(() => { document.documentElement.dataset.theme = theme; }, [theme]);
  useEffect(() => {
    function key(event: KeyboardEvent) {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        setCommand((value) => !value);
      }
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, []);

  async function signOut() {
    try {
      await api("/api/v1/auth/logout", { method: "POST" });
      cache.clear();
      // A full navigation discards private Next router and query state.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/login");
    } catch (error) { toast.error(error instanceof Error ? error.message : "Could not sign out"); }
  }

  async function toggleTheme() {
    const next = document.documentElement.dataset.theme === "dark" || (theme === "system" && matchMedia("(prefers-color-scheme: dark)").matches) ? "light" : "dark";
    try {
      await api("/api/v1/auth/me", { method: "PATCH", body: { theme: next } });
      router.refresh();
    } catch (error) { toast.error(error instanceof Error ? error.message : "Could not change theme"); }
  }

  function navigationList(compact: boolean) {
    return <nav aria-label="Main navigation" className="navigation">
      {visible.map((group) => <section key={group.group}>
        {!compact && <p>{group.group}</p>}
        {group.links.map(({ href, title, icon: Icon }) =>
          <Link href={href} key={href} title={compact ? title : undefined} aria-current={current?.href === href ? "page" : undefined}
            onClick={() => setDrawer(false)}>
            <Icon size={18} aria-hidden="true" /><span className={compact ? "sr-only" : undefined}>{title}</span>
          </Link>)}
      </section>)}
    </nav>;
  }

  return <div className="shell" data-collapsed={collapsed}>
    <a className="skip-link" href="#main-content">Skip to content</a>
    <aside className="sidebar">
      <Link href="/dashboard" aria-label="CrawlMind overview" className="sidebar-brand"><Brand compact={collapsed} /></Link>
      {navigationList(collapsed)}
      <div className="sidebar-bottom"><Gauge size={17} aria-hidden="true" />{!collapsed && <span>Self-hosted workspace</span>}</div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="topbar-left">
          <Button variant="ghost" className="collapse-control" aria-label={collapsed ? "Expand navigation" : "Collapse navigation"} onClick={() => setCollapsed(!collapsed)}>
            {collapsed ? <PanelLeftOpen size={19} /> : <PanelLeftClose size={19} />}
          </Button>
          <Button variant="ghost" className="mobile-control" aria-label="Open navigation" onClick={() => setDrawer(true)}><Menu size={20} /></Button>
          <div className="breadcrumbs" aria-label="Breadcrumb"><Link href="/dashboard">Workspace</Link><span>/</span><strong>{current?.title ?? "Overview"}</strong></div>
        </div>
        <div className="topbar-right">
          <Button variant="secondary" className="command-trigger" onClick={() => setCommand(true)} aria-label="Open command palette">
            <Search size={16} /><span>Find a page</span><kbd>Ctrl K</kbd>
          </Button>
          <Button variant="ghost" onClick={() => void toggleTheme()} aria-label="Toggle light and dark theme" title="Switch theme">
            {theme === "dark" ? <Sun size={18} /> : <Moon size={18} />}
          </Button>
          <details className="account"><summary><span className="avatar">{actor.display_name.slice(0, 2).toUpperCase()}</span><span className="account-name">{actor.display_name}</span><ChevronDown size={15} /></summary>
            <div className="account-menu"><p>{actor.email}</p><Link href="/settings/profile"><Settings size={16} /> Account settings</Link>
              <button type="button" onClick={() => void signOut()}><LogOut size={16} /> Sign out</button></div>
          </details>
        </div>
      </header>
      <main id="main-content" tabIndex={-1} className="main">{children}</main>
    </div>
    <Popup open={drawer} onOpenChange={setDrawer} title="Navigation"><div className="mobile-nav">{navigationList(false)}</div></Popup>
    <Popup open={command} onOpenChange={setCommand} title="Find a page">
      <input autoFocus aria-label="Search pages" placeholder="Search pages…" value={search} onChange={(event) => setSearch(event.target.value)} />
      <div className="command-results">{links.filter((entry) => entry.title.toLowerCase().includes(search.toLowerCase())).map((entry) =>
        <Link href={entry.href} key={entry.href} onClick={() => { setCommand(false); setSearch(""); }}><entry.icon size={17} />{entry.title}</Link>)}</div>
    </Popup>
  </div>;
}
