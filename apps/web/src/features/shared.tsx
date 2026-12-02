"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { Field, useResource } from "@/components/ui";
import type { Schema } from "@/lib/api";

export const PAGE_SIZE = 20;
export const jobPath = (id: string) => `/api/v1/jobs/${encodeURIComponent(id)}`;

export function useJobs() {
  return useResource<Schema<"JobPage">>("/api/v1/jobs", { page_size: 200, sort: "name", order: "asc" });
}

export function JobSelect({ value, onChange, optional = true }: {
  value: string; onChange: (id: string) => void; optional?: boolean;
}) {
  const jobs = useJobs();
  return <Field label="Scraping job"><select value={value} required={!optional} onChange={(event) => onChange(event.target.value)}>
    <option value="">{optional ? "All jobs" : "Select a job"}</option>
    {jobs.data?.items.map((item) => <option key={item.id} value={item.id}>{item.name}</option>)}
  </select>
  {jobs.error && <small className="field-error">{jobs.error.message}</small>}
  {jobs.data && jobs.data.total > jobs.data.items.length && <small>Open a job directly to see its associated activity.</small>}
  </Field>;
}

export function JobLink({ id, name }: { id: string; name?: string }) {
  return <Link href={`/jobs/${id}`} className="table-link">{name || id.slice(0, 8)}</Link>;
}

export function Details({ entries }: { entries: [string, ReactNode][] }) {
  return <dl className="detail-list">{entries.map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value ?? "—"}</dd></div>)}</dl>;
}

export function milliseconds(value: number | null | undefined) {
  if (value == null) return "—";
  return value < 1000 ? `${value} ms` : `${(value / 1000).toFixed(1)} s`;
}
