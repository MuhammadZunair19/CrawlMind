"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState, type ReactNode } from "react";
import { Plus, Trash2 } from "lucide-react";
import { z } from "zod";
import { Button, Failure, Field, Heading, Json, Section } from "@/components/ui";
import { api, safeExternalLink, type Schema } from "@/lib/api";
import { jobPath } from "./shared";

type FieldDraft = Schema<"ExtractionField"> & { key: number };
type JobConfig = Schema<"JobExecutionConfiguration">;
type Recovery = Schema<"RecoveryPolicy">;
const steps = ["Website", "Extraction", "Pagination", "Execution", "Self-healing", "Review"];

const newField = (key: number): FieldDraft => ({
  key, name: "", selector: "", selector_kind: "css", value_type: "string", required: true, multiple: false,
});
const defaultConfig: JobConfig = {
  render_mode: "auto", extraction_strategy: "deterministic", identity_fields: [], ai_fields: [], ai_allow_fallback: false,
  pagination: { link_selector: "a[rel='next']", max_pages: 1, crawl_depth: 0, same_domain: true },
  concurrency_limit: 1, requests_per_second: 1, retry_limit: 2, request_timeout_seconds: 30,
};
const defaultPolicy: Recovery = {
  mode: "disabled", allow_ai: false, auto_rollback: true, minimum_score: 0.85,
  minimum_samples: 2, maximum_attempts: 3, maximum_changed_fields: 3, cooldown_seconds: 300,
};

export const websiteSchema = z.object({
  name: z.string().trim().min(1, "Enter a job name").max(200),
  url: z.string().refine((value) => !!safeExternalLink(value), "Enter an HTTP or HTTPS URL without credentials"),
});

const options = (items: readonly string[]) => items.map((value) => <option key={value} value={value}>{value}</option>);

export function JobWizard({ job, version, policy, proposal }: {
  job?: Schema<"JobResponse">; version?: Schema<"JobVersionResponse">; policy?: Recovery;
  proposal?: Schema<"SchemaProposal">;
}) {
  const router = useRouter();
  const cache = useQueryClient();
  const [step, setStep] = useState(0);
  const [name, setName] = useState(job?.name ?? "");
  const [description, setDescription] = useState(job?.description ?? "");
  const [url, setUrl] = useState(job?.target_url ?? "");
  const [enabled, setEnabled] = useState(job?.enabled ?? true);
  const [config, setConfig] = useState<JobConfig>(() => {
    const persisted = { ...version?.configuration };
    delete persisted.target_url;
    return { ...defaultConfig, ...persisted };
  });
  const [recovery, setRecovery] = useState<Recovery>({ ...defaultPolicy, ...policy });
  const [fields, setFields] = useState<FieldDraft[]>(() => {
    const persisted = (version?.extraction_schema?.fields as Schema<"ExtractionField">[] | undefined);
    return persisted?.map((field, index) => ({ ...field, key: index })) ?? proposal?.fields.map((field, index) =>
      ({ ...newField(index), name: field.name, description: field.description, value_type: field.data_type,
        required: field.required, multiple: field.multiple })) ?? [newField(0)];
  });
  const [nextKey, setNextKey] = useState(fields.length);
  const [message, setMessage] = useState("");
  function changeConfig<K extends keyof JobConfig>(key: K, value: JobConfig[K]) {
    setConfig((current) => ({ ...current, [key]: value }));
  }
  function fieldChange(index: number, value: Partial<FieldDraft>) {
    setFields((previous) => previous.map((field, row) => row === index ? { ...field, ...value } : field));
    if (value.name !== undefined) {
      const previous = fields[index].name;
      setConfig((old) => ({
        ...old,
        identity_fields: old.identity_fields?.map((entry) => entry === previous ? value.name! : entry),
        ai_fields: old.ai_fields?.map((entry) => entry === previous ? value.name! : entry),
      }));
    }
  }
  function toggleField(key: "identity_fields" | "ai_fields", field: string, checked: boolean) {
    changeConfig(key, checked ? [...new Set([...(config[key] ?? []), field])] : config[key]?.filter((entry) => entry !== field));
  }
  const data: Schema<"JobCreate"> = {
    name: name.trim(), description: description.trim() || null, target_url: url.trim(), enabled,
    configuration: {
      ...config, record_container: config.record_container?.trim() || null,
      ai_fields: config.extraction_strategy === "hybrid" ? config.ai_fields : [],
      ai_allow_fallback: config.extraction_strategy === "hybrid" && !!config.ai_allow_fallback,
    },
    extraction_schema: { fields: fields.map(({ key, ...field }) => {
      void key;
      return { ...field, name: field.name.trim(), selector: field.selector.trim(), description: field.description?.trim() || null, attribute: field.attribute?.trim() || null };
    }) },
    recovery_policy: recovery,
  };
  const save = useMutation({
    mutationFn: () => api<Schema<"JobResponse">>(job ? jobPath(job.id) : "/api/v1/jobs", { method: job ? "PATCH" : "POST", body: data }),
    onSuccess: (stored) => {
      void cache.invalidateQueries();
      router.push(`/jobs/${stored.id}`);
    },
  });

  function stepError(): string | undefined {
    if (step === 0) {
      const result = websiteSchema.safeParse({ name, url });
      return result.success ? undefined : result.error.issues[0].message;
    }
    if (step === 1) {
      if (fields.some((field) => !/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(field.name.trim()) || !field.selector.trim())) {
        return "Give every field a valid identifier and a selector.";
      }
      if (new Set(fields.map((field) => field.name.trim())).size !== fields.length) return "Extraction field names must be unique.";
      if (config.record_container && !config.identity_fields?.length) return "Select at least one stable identity field for the record container.";
      if (config.identity_fields?.some((identity) => !fields.some((field) => field.name === identity && field.required && !field.multiple))) {
        return "Identity fields must be required and single-valued.";
      }
      if (config.extraction_strategy === "hybrid" && !config.ai_fields?.length) return "Select at least one field that may use AI.";
    }
    if (step === 2 && !config.pagination?.link_selector?.trim()) return "Enter a pagination selector.";
    if (step === 4 && recovery.mode !== "disabled" && config.extraction_strategy !== "deterministic") {
      return "Recovery requires deterministic extraction.";
    }
  }

  const number = (title: string, value: number | undefined, set: (value: number) => void, min: number, max: number, step = 1) =>
    <Field label={title}><input type="number" required min={min} max={max} step={step} value={value ?? min} onChange={(event) => set(Number(event.target.value))} /></Field>;
  const pagination = config.pagination ?? defaultConfig.pagination!;
  const content: ReactNode[] = [
    <div key="website" className="form-grid">
      <Field label="Job name"><input value={name} maxLength={200} onChange={(event) => setName(event.target.value)} /></Field>
      <Field label="Starting URL"><input type="url" value={url} placeholder="https://example.com/catalog" onChange={(event) => setUrl(event.target.value)} /></Field>
      <Field label="Rendering mode"><select value={config.render_mode} onChange={(event) => changeConfig("render_mode", event.target.value as Schema<"RenderMode">)}>{options(["auto", "http", "browser"])}</select></Field>
      <Field label="Description"><textarea value={description} maxLength={5000} onChange={(event) => setDescription(event.target.value)} /></Field>
      <label className="checkbox"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} /> Job enabled</label>
    </div>,
    <div key="extraction" className="stack">
      <div className="form-grid">
        <Field label="Extraction strategy"><select value={config.extraction_strategy} onChange={(event) => changeConfig("extraction_strategy", event.target.value as JobConfig["extraction_strategy"])}>{options(["deterministic", "ai", "hybrid"])}</select></Field>
        <Field label="Record container" hint="CSS selector for each repeated item. Choose stable identity fields below.">
          <input value={config.record_container ?? ""} maxLength={160} placeholder=".product" onChange={(event) => changeConfig("record_container", event.target.value)} /></Field>
      </div>
      {fields.map((field, index) => <div className="item-card form-grid" key={field.key}>
        <Field label="Field name"><input value={field.name} maxLength={64} placeholder="title" onChange={(event) => fieldChange(index, { name: event.target.value })} /></Field>
        <Field label="Field description"><input value={field.description ?? ""} maxLength={250} onChange={(event) => fieldChange(index, { description: event.target.value })} /></Field>
        <Field label="Selector"><input className="mono" value={field.selector} maxLength={2000} placeholder="h2.product-name" onChange={(event) => fieldChange(index, { selector: event.target.value })} /></Field>
        <Field label="Selector type"><select value={field.selector_kind} onChange={(event) => fieldChange(index, { selector_kind: event.target.value as Schema<"SelectorKind"> })}>{options(["css", "xpath", "metadata"])}</select></Field>
        <Field label="Data type"><select value={field.value_type} onChange={(event) => fieldChange(index, { value_type: event.target.value as Schema<"ValueType"> })}>{options(["string", "integer", "number", "boolean", "url"])}</select></Field>
        <Field label="Attribute"><input value={field.attribute ?? ""} maxLength={100} placeholder="href" onChange={(event) => fieldChange(index, { attribute: event.target.value })} /></Field>
        <Field label="Normalization"><select value={config.field_formats?.[field.name] ?? ""} onChange={(event) => {
          const formats = { ...config.field_formats };
          if (event.target.value) formats[field.name] = event.target.value as Schema<"FieldFormat">;
          else delete formats[field.name];
          changeConfig("field_formats", formats);
        }}><option value="">Default</option>{options(["text", "money", "date", "datetime", "url"])}</select></Field>
        <div className="actions">
          <label className="checkbox"><input type="checkbox" checked={field.required ?? true} onChange={(event) => fieldChange(index, { required: event.target.checked })} /> Required</label>
          <label className="checkbox"><input type="checkbox" checked={field.multiple ?? false} onChange={(event) => fieldChange(index, { multiple: event.target.checked })} /> Multiple values</label>
          <label className="checkbox"><input type="checkbox" disabled={!field.name} checked={!!config.identity_fields?.includes(field.name)} onChange={(event) => toggleField("identity_fields", field.name, event.target.checked)} /> Identity field</label>
          {config.extraction_strategy === "hybrid" && <label className="checkbox"><input type="checkbox" disabled={!field.name} checked={!!config.ai_fields?.includes(field.name)} onChange={(event) => toggleField("ai_fields", field.name, event.target.checked)} /> Allow AI</label>}
          <Button variant="ghost" disabled={fields.length <= 1} aria-label={`Remove field ${index + 1}`} onClick={() => {
            setFields((previous) => previous.filter((item) => item.key !== field.key));
            const formats = { ...config.field_formats };
            delete formats[field.name];
            setConfig((previous) => ({ ...previous, field_formats: formats,
              identity_fields: previous.identity_fields?.filter((entry) => entry !== field.name),
              ai_fields: previous.ai_fields?.filter((entry) => entry !== field.name) }));
          }}><Trash2 size={16} /></Button>
        </div>
      </div>)}
      <div className="actions"><Button variant="secondary" disabled={fields.length >= 100} onClick={() => { setFields([...fields, newField(nextKey)]); setNextKey(nextKey + 1); }}><Plus size={16} /> Add field</Button>
        {config.extraction_strategy === "hybrid" && <label className="checkbox"><input type="checkbox" checked={!!config.ai_allow_fallback} onChange={(event) => changeConfig("ai_allow_fallback", event.target.checked)} /> Allow deterministic fallback</label>}
      </div>
    </div>,
    <div key="pagination" className="form-grid">
      <Field label="Pagination selector"><input className="mono" value={pagination.link_selector ?? ""} onChange={(event) => changeConfig("pagination", { ...pagination, link_selector: event.target.value })} /></Field>
      {number("Maximum pages", pagination.max_pages, (value) => changeConfig("pagination", { ...pagination, max_pages: value }), 1, 1000)}
      {number("Crawl depth", pagination.crawl_depth, (value) => changeConfig("pagination", { ...pagination, crawl_depth: value }), 0, 10)}
      <label className="checkbox"><input type="checkbox" checked={pagination.same_domain ?? true} onChange={(event) => changeConfig("pagination", { ...pagination, same_domain: event.target.checked })} /> Follow links on the same domain</label>
    </div>,
    <div key="execution" className="form-grid">
      {number("Request timeout (seconds)", config.request_timeout_seconds, (value) => changeConfig("request_timeout_seconds", value), 1, 300)}
      {number("Retry limit", config.retry_limit, (value) => changeConfig("retry_limit", value), 0, 5)}
      {number("Requests per second", config.requests_per_second, (value) => changeConfig("requests_per_second", value), 0.1, 100, 0.1)}
      {number("Crawl concurrency", config.concurrency_limit, (value) => changeConfig("concurrency_limit", value), 1, 50)}
      <p className="muted">The server enforces deployment limits, destination validation, and robots.txt.</p>
    </div>,
    <div key="recovery" className="form-grid">
      <Field label="Recovery policy"><select value={recovery.mode} onChange={(event) => setRecovery({ ...recovery, mode: event.target.value as Schema<"PolicyMode"> })}>
        <option value="disabled">Disabled</option><option value="suggest_only">Suggest only · require approval</option><option value="auto_recover">Automatic recovery when eligible</option>
      </select></Field>
      <div className="actions">
        <label className="checkbox"><input type="checkbox" checked={!!recovery.allow_ai} onChange={(event) => setRecovery({ ...recovery, allow_ai: event.target.checked })} /> Allow local AI advice</label>
        <label className="checkbox"><input type="checkbox" checked={!!recovery.auto_rollback} onChange={(event) => setRecovery({ ...recovery, auto_rollback: event.target.checked })} /> Roll back failed verification</label>
      </div>
      {number("Minimum validation score", recovery.minimum_score, (value) => setRecovery({ ...recovery, minimum_score: value }), 0.6, 1, 0.01)}
      {number("Minimum samples", recovery.minimum_samples, (value) => setRecovery({ ...recovery, minimum_samples: value }), 2, 24)}
      {number("Maximum recovery attempts", recovery.maximum_attempts, (value) => setRecovery({ ...recovery, maximum_attempts: value }), 1, 5)}
      {number("Maximum changed fields", recovery.maximum_changed_fields, (value) => setRecovery({ ...recovery, maximum_changed_fields: value }), 1, 6)}
      {number("Cooldown (seconds)", recovery.cooldown_seconds, (value) => setRecovery({ ...recovery, cooldown_seconds: value }), 0, 86400)}
    </div>,
    <div key="review" className="stack"><p>Confirm the destination and extraction fields before saving. A configuration change creates an immutable version.</p><Json value={data} /></div>,
  ];
  return <>
    <Heading title={job ? "Edit scraping job" : "New scraping job"} description="Build a versioned configuration for a website you are authorized to scrape." />
    <ol className="wizard-steps" aria-label="Job setup steps">{steps.map((item, index) => <li key={item} aria-current={index === step ? "step" : undefined}>{item}</li>)}</ol>
    <Section title={steps[step]}>
      <form className="form-stack" onSubmit={(event) => {
        event.preventDefault();
        const error = stepError();
        setMessage(error ?? "");
        if (error) return;
        if (step < steps.length - 1) setStep(step + 1);
        else save.mutate();
      }}>
        {content[step]}
        {message && <p className="field-error" role="alert">{message}</p>}
        {save.error && <Failure error={save.error} />}
        <div className="actions">
          <Button variant="secondary" disabled={step === 0 || save.isPending} onClick={() => { setStep(step - 1); setMessage(""); }}>Back</Button>
          <Button type="submit" disabled={save.isPending}>{save.isPending ? "Saving…" : step < steps.length - 1 ? "Continue" : job ? "Save changes" : "Create job"}</Button>
        </div>
      </form>
    </Section>
  </>;
}
