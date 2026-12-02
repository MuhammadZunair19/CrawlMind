"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { ColumnDef } from "@tanstack/react-table";
import { Download } from "lucide-react";
import Link from "next/link";
import { useTime } from "@/components/providers";
import { Action, Button, DataTable, Empty, Failure, Field, Heading, Json, Pagination, Result, Section, Status, useResource } from "@/components/ui";
import { api, apiResponse, apiUrl, safeExternalLink, type Schema } from "@/lib/api";
import { Details, JobLink, JobSelect, PAGE_SIZE, jobPath } from "./shared";

type RecordView = Schema<"RecordResponse">;

export function RecordsExplorer({ jobId, runId, initialJobId, embedded = false }: {
  jobId?: string; runId?: string; initialJobId?: string; embedded?: boolean;
}) {
  const date = useTime();
  const [job, setJob] = useState(jobId ?? initialJobId ?? "");
  const [page, setPage] = useState(1);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState("last_seen_at");
  const [column, setColumn] = useState("");
  const filters = { job_id: job, run_id: runId, search };
  const records = useResource<Schema<"RecordPage">>("/api/v1/records", { ...filters, page, page_size: PAGE_SIZE, sort });
  const jobInfo = useResource<Schema<"JobResponse">>(jobPath(job), undefined, undefined, !!job);
  const version = useResource<Schema<"JobVersionResponse">>(
    `${jobPath(job)}/versions/${jobInfo.data?.current_version ?? 1}`, undefined, undefined, !!jobInfo.data,
  );
  const savedFields = (version.data?.extraction_schema?.fields as Schema<"ExtractionField">[] | undefined)?.map((field) => field.name);
  const exportFiles = useMutation({
    mutationFn: async (format: "csv" | "json") => {
      const response = await apiResponse(apiUrl("/api/v1/records/export", { format, ...filters }));
      const href = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = href;
      link.download = `crawlmind-records.${format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(href), 2000);
    },
  });
  return <>
    {!embedded && <Heading title="Data explorer" description="Inspect extracted values, evidence, and historical observations." />}
    <Section title={runId ? "Records observed by this run" : "Extracted records"}>
      <form className="filter-bar" onSubmit={(event) => { event.preventDefault(); setPage(1); setSearch(searchInput.trim()); }}>
        {!jobId && !runId && <JobSelect value={job} onChange={(value) => { setJob(value); setPage(1); setColumn(""); }} />}
        <Field label="Search extracted values"><input type="search" maxLength={100} value={searchInput} onChange={(event) => setSearchInput(event.target.value)} /></Field>
        <Field label="Sort"><select value={sort} onChange={(event) => { setSort(event.target.value); setPage(1); }}>
          <option value="last_seen_at">Last seen</option><option value="first_seen_at">First seen</option><option value="source_url">Source URL</option>
        </select></Field>
        <Button type="submit" variant="secondary">Search</Button>
      </form>
      <div className="actions pb-4">
        <Button variant="secondary" disabled={exportFiles.isPending} onClick={() => exportFiles.mutate("csv")}><Download size={16} /> Export CSV</Button>
        <Button variant="secondary" disabled={exportFiles.isPending} onClick={() => exportFiles.mutate("json")}><Download size={16} /> Export JSON</Button>
        {exportFiles.isPending && <span role="status">Preparing export…</span>}
      </div>
      {exportFiles.error && <Failure error={exportFiles.error} />}
      <Result resource={records}>{(result) => {
        const fields = savedFields ?? [...new Set(result.items.flatMap((item) => Object.keys(item.data)))];
        const columns: ColumnDef<RecordView>[] = [
          { header: "Record", cell: ({ row }) => <Link className="table-link mono" href={`/data/${row.original.id}`}>{row.original.id.slice(0, 8)}</Link> },
          ...(column && fields.includes(column) ? [column] : fields.slice(0, 8)).map((name): ColumnDef<RecordView> =>
            ({ header: name, id: `field-${name}`, cell: ({ row }) => {
              const value = row.original.data[name];
              return <span className="truncate" title={compact(value)}>{compact(value)}</span>;
            } })),
          { header: "Last seen", cell: ({ row }) => date(row.original.last_seen_at) },
        ];
        return <>
          {fields.length > 1 && <div className="filter-bar"><Field label="Visible field">
            <select value={column} onChange={(event) => setColumn(event.target.value)}>
              <option value="">Default columns</option>{fields.map((field) => <option key={field} value={field}>{field}</option>)}
            </select></Field></div>}
          <DataTable items={result.items} columns={columns} empty="No extracted records match these filters" />
          <Pagination page={page} onPage={setPage} total={result.total} perPage={PAGE_SIZE} items={result.items.length} />
        </>;
      }}</Result>
    </Section>
  </>;
}

function compact(value: unknown) {
  return value == null ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value);
}

export function RecordDetails({ id }: { id: string }) {
  const time = useTime();
  const [page, setPage] = useState(1);
  const [semantic, setSemantic] = useState(false);
  const [field, setField] = useState("");
  const path = `/api/v1/records/${id}`;
  const record = useResource<RecordView>(path);
  const history = useResource<Schema<"ObservationView">[]>(`${path}/observations`, { offset: (page - 1) * PAGE_SIZE, limit: PAGE_SIZE });
  const service = useResource<Schema<"LocalStatus">>("/api/v1/ai/status");
  const similar = useResource<Schema<"SimilarRecord">[]>(`${path}/similar`, { fields: field }, undefined, semantic && !!field);
  return <Result resource={record}>{(data) => {
    const source = safeExternalLink(data.source_url);
    return <>
      <Heading title="Record details" description={`Schema version ${data.schema_version}`} actions={<Link href={`/data?job=${data.job_id}`} className="button button-secondary">Back to records</Link>} />
      <div className="stack">
        <Section title="Record identity"><Details entries={[
          ["Job", <JobLink key="job" id={data.job_id} />],
          ["Source", source ? <a key="source" href={source} className="text-link" target="_blank" rel="noopener noreferrer">{data.source_url}</a> : data.source_url],
          ["First seen", time(data.first_seen_at)], ["Last seen", time(data.last_seen_at)],
          ["Content fingerprint", <code key="hash" className="mono">{data.content_hash}</code>],
        ]} /></Section>
        <div className="two-col"><Section title="Extracted values"><Json value={data.data} /></Section>
          <Section title="Extraction evidence"><Json value={data.extraction_evidence} /></Section></div>
        <Section title="Historical observations"><Result resource={history}>{(items) => <>
          <DataTable items={items} empty="No observations recorded" columns={[
            { header: "Run", cell: ({ row }) => <Link className="table-link" href={`/executions/${row.original.run_id}`}>{row.original.run_id.slice(0, 8)}</Link> },
            { header: "Observed", cell: ({ row }) => time(row.original.observed_at) },
            { header: "Schema", accessorKey: "schema_version" },
            { header: "Values", cell: ({ row }) => <details><summary>Inspect</summary><Json value={row.original.observed_data} /></details> },
          ]} />
          <Pagination page={page} onPage={setPage} items={items.length} perPage={PAGE_SIZE} />
        </>}</Result></Section>
        <Section title="Semantic suggestions"><Result resource={service}>{(state) => state.semantic_suggestions_enabled ? <div className="stack">
          <p className="muted">Similarity is advisory. It does not establish that two records are identical.</p>
          <Field label="Comparison field"><select value={field} onChange={(event) => { setField(event.target.value); setSemantic(false); }}>
            <option value="">Choose a field</option>{Object.keys(data.data).map((key) => <option value={key} key={key}>{key}</option>)}
          </select></Field>
          <div className="actions"><Action title="Queue embedding" disabled={!field} invoke={() => api(`${path}/embedding`, { method: "POST", body: { fields: [field] } })} />
            <Button variant="secondary" disabled={!field} onClick={() => { setSemantic(true); if (semantic) void similar.refetch(); }}>Find similar records</Button></div>
          {semantic && <Result resource={similar}>{(items) => <DataTable items={items} columns={[
            { header: "Record", cell: ({ row }) => <Link className="table-link" href={`/data/${row.original.record_id}`}>{row.original.record_id.slice(0, 8)}</Link> },
            { header: "Similarity", cell: ({ row }) => row.original.similarity.toFixed(3) }, { header: "Model", accessorKey: "model" },
          ]} />}</Result>}
        </div> : <Empty title="Semantic suggestions unavailable" description="Optional local MiniLM embeddings must be configured by an operator.">
          <Status value={state.embeddings_enabled ? "unavailable" : "disabled"} /></Empty>}</Result></Section>
      </div>
    </>;
  }}</Result>;
}
