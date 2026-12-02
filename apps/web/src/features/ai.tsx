"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { Sparkles } from "lucide-react";
import { useTime } from "@/components/providers";
import { Action, Button, DataTable, Empty, Failure, Field, Heading, Json, Pagination, Result, Section, Status, label, useResource } from "@/components/ui";
import { api, safeExternalLink, type Schema } from "@/lib/api";
import { Details, milliseconds, PAGE_SIZE } from "./shared";

type Accepted = Schema<"Accepted">;
type Operation = Schema<"OperationResponse">;
const active = (status: string) => status === "queued" || status === "running";
const kinds = ["schema", "selectors", "extract"] as const;
type Kind = typeof kinds[number];
const titles: Record<Kind, string> = { schema: "Generate schema", selectors: "Generate selectors", extract: "Test extraction" };

function parse(text: string, description: string): unknown {
  try { return JSON.parse(text); }
  catch { throw new Error(`${description} must be valid JSON.`); }
}

export function AIPlayground() {
  const cache = useQueryClient();
  const time = useTime();
  const [kind, setKind] = useState<Kind>("schema");
  const [instruction, setInstruction] = useState("");
  const [url, setUrl] = useState("");
  const [renderMode, setRenderMode] = useState("http");
  const [recordContainer, setRecordContainer] = useState("");
  const [schema, setSchema] = useState("");
  const [selectors, setSelectors] = useState("");
  const [strategy, setStrategy] = useState("ai");
  const [aiFields, setAiFields] = useState("");
  const [fallback, setFallback] = useState(false);
  const [id, setId] = useState("");
  const [page, setPage] = useState(1);
  const state = useResource<Schema<"LocalStatus">>("/api/v1/ai/status", undefined, 20_000);
  const history = useResource<Schema<"OperationPage">>("/api/v1/ai/operations", { page, page_size: PAGE_SIZE },
    (result) => result.items.some((item) => active(item.status)));
  const operation = useResource<Operation>(`/api/v1/ai/operations/${id}`, undefined, (result) => active(result.status), !!id);
  const submit = useMutation({
    mutationFn: async () => {
      if (kind === "schema") return api<Accepted>("/api/v1/ai/schema/generate", { method: "POST", body: { instruction } });
      if (!safeExternalLink(url)) throw new Error("Enter an HTTP or HTTPS destination without credentials.");
      const body = {
        url, render_mode: renderMode, record_container: recordContainer || null,
        schema_proposal: parse(schema, "Schema proposal"),
      };
      if (kind === "selectors") return api<Accepted>("/api/v1/ai/selectors/generate", { method: "POST", body });
      return api<Accepted>("/api/v1/ai/extract", { method: "POST", body: {
        ...body, strategy,
        extraction_schema: strategy !== "ai" ? parse(selectors, "Extraction selectors") : null,
        ai_fields: strategy === "hybrid" ? aiFields.split(",").map((field) => field.trim()).filter(Boolean) : [],
        allow_fallback: strategy === "hybrid" && fallback,
      } });
    },
    onSuccess(value) { setId(value.operation_id); void cache.invalidateQueries({ queryKey: ["/api/v1/ai/operations"] }); },
  });
  const ready = state.data?.state === "ready";
  return <>
    <Heading title="AI playground" description="Review local model outputs before applying anything to a job." />
    <div className="stack">
      <Section title="Local AI" right={state.data ? <Status value={state.data.state} /> : undefined}>
        <Result resource={state}>{(data) => <Details entries={[
          ["Configured model", data.model?.name ?? "—"],
          ["Model digest", data.model?.digest ? <code key="digest" className="mono">{data.model.digest}</code> : "—"],
          ["Status", data.state === "disabled" ? "Local inference is disabled for this deployment." : data.error_code ?? label(data.state)],
          ["Offline embeddings", data.embeddings_enabled ? "Enabled" : "Disabled"],
        ]} />}</Result>
      </Section>
      <div className="two-col">
        <Section title="Try an operation">
          <nav className="tabs mb-4" aria-label="AI operation types">{kinds.map((item) => <button type="button" key={item} aria-current={kind === item ? "page" : undefined}
            onClick={() => { setKind(item); submit.reset(); }}>{titles[item]}</button>)}</nav>
          <form className="form-stack" onSubmit={(event) => { event.preventDefault(); submit.mutate(); }}>
            {kind === "schema" ? <Field label="Describe what to extract">
              <textarea minLength={3} maxLength={2000} required value={instruction} onChange={(event) => setInstruction(event.target.value)}
                placeholder="Extract product titles, prices, ratings, and availability." />
            </Field> : <>
              <Field label="Website URL"><input type="url" required value={url} onChange={(event) => setUrl(event.target.value)} /></Field>
              <div className="form-grid">
                <Field label="Render mode"><select value={renderMode} onChange={(event) => setRenderMode(event.target.value)}><option value="http">HTTP</option><option value="browser">Browser</option><option value="auto">Automatic</option></select></Field>
                <Field label="Record container"><input value={recordContainer} maxLength={160} onChange={(event) => setRecordContainer(event.target.value)} /></Field>
              </div>
              <Field label="Schema proposal JSON"><textarea className="mono" required value={schema} onChange={(event) => setSchema(event.target.value)} /></Field>
              {kind === "extract" && <>
                <Field label="Strategy"><select value={strategy} onChange={(event) => setStrategy(event.target.value)}><option value="ai">Local AI</option><option value="deterministic">Deterministic</option><option value="hybrid">Hybrid</option></select></Field>
                {strategy !== "ai" && <Field label="Extraction schema JSON"><textarea className="mono" required value={selectors} onChange={(event) => setSelectors(event.target.value)} /></Field>}
                {strategy === "hybrid" && <>
                  <Field label="Fields allowed to use AI"><input required value={aiFields} onChange={(event) => setAiFields(event.target.value)} placeholder="title, price" /></Field>
                  <label className="checkbox"><input type="checkbox" checked={fallback} onChange={(event) => setFallback(event.target.checked)} /> Allow deterministic fallback</label>
                </>}
              </>}
            </>}
            {submit.error && <Failure error={submit.error} />}
            <Button type="submit" disabled={!ready || submit.isPending}><Sparkles size={17} />{submit.isPending ? "Queuing…" : titles[kind]}</Button>
          </form>
        </Section>
        <Section title="Operation result">
          {id ? <Result resource={operation}>{(result) => {
            const fields = (result.operation_type === "schema" ? result.result?.fields : undefined) as Schema<"ProposedField">[] | undefined;
            return <div className="stack">
              <Details entries={[
                ["Status", <Status key="state" value={result.status} />],
                ["Model", result.model_identifier], ["Latency", milliseconds(result.duration_ms)],
                ["Prompt version", result.prompt_version], ["Error", result.error_message ?? result.error_code],
              ]} />
              {active(result.status) && <Action title="Cancel operation" invoke={() => api(`/api/v1/ai/operations/${id}/cancel`, { method: "POST" })} />}
              {fields && <DataTable items={fields} columns={[
                { header: "Field", accessorKey: "name" }, { header: "Type", accessorKey: "data_type" },
                { header: "Required", cell: ({ row }) => row.original.required ? "Yes" : "No" },
              ]} />}
              {result.result && <Json value={result.result} />}
              {result.validation && <div><h3 className="font-semibold mb-2">Validation</h3><Json value={result.validation} /></div>}
              {result.status === "succeeded" && fields && <div className="actions">
                <Button variant="secondary" onClick={() => { setSchema(JSON.stringify({ fields }, null, 2)); setKind("selectors"); }}>Use schema for selector generation</Button>
                <Link href={`/jobs/new?proposal=${id}`} className="button button-primary">Review in job wizard</Link>
              </div>}
            </div>;
          }}</Result> : <Empty title="No operation selected" description="Submit a request or select a previous operation." />}
        </Section>
      </div>
      <Section title="Your AI operations">
        <Result resource={history}>{(result) => <>
          <DataTable items={result.items} empty="No local AI operations yet" columns={[
            { header: "Operation", cell: ({ row }) => <Button variant="ghost" onClick={() => setId(row.original.id)}>{label(row.original.operation_type)} · {row.original.id.slice(0, 8)}</Button> },
            { header: "Status", cell: ({ row }) => <Status value={row.original.status} /> },
            { header: "Model", accessorKey: "model_identifier" },
            { header: "Duration", cell: ({ row }) => milliseconds(row.original.duration_ms) },
            { header: "Submitted", cell: ({ row }) => time(row.original.created_at) },
          ]} />
          <Pagination page={page} onPage={setPage} total={result.total} perPage={PAGE_SIZE} items={result.items.length} />
        </>}</Result>
      </Section>
    </div>
  </>;
}
