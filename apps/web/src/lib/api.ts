import type { components, paths } from "./api.generated";

export type Schema<K extends keyof components["schemas"]> = components["schemas"][K];
type GetPath = { [K in keyof paths]: paths[K]["get"] extends { responses: object } ? K : never }[keyof paths];
type JsonBody<T> = T extends { content: { "application/json": infer Result } } ? Result : never;
type ReadResult<K extends GetPath> = paths[K]["get"] extends { responses: { 200: infer Success } }
  ? JsonBody<Success>
  : never;

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string,
    public correlation: string | null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export type Filters = Record<string, string | number | boolean | null | undefined>;

export function apiUrl(path: string, filters: Filters = {}) {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
  }
  return query.size ? `${path}?${query}` : path;
}

function csrfCookie(): string | undefined {
  if (typeof document === "undefined") return;
  return document.cookie.split("; ").find((entry) => entry.startsWith("crawlmind_csrf="))?.slice("crawlmind_csrf=".length);
}

export async function apiResponse(
  path: string,
  { method = "GET", body, signal, idempotencyKey }: { method?: string; body?: unknown; signal?: AbortSignal; idempotencyKey?: string } = {},
) {
  const headers = new Headers({ Accept: "application/json" });
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const token = csrfCookie();
  if (method !== "GET" && token) headers.set("X-CSRF-Token", token);
  if (idempotencyKey) headers.set("Idempotency-Key", idempotencyKey);
  const value = await fetch(path, {
    method,
    credentials: "same-origin",
    cache: "no-store",
    headers,
    signal,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!value.ok) {
    const payload = await value.json().catch(() => ({}));
    const details = payload.error?.details?.map((issue: { location: string[]; message: string }) =>
      `${issue.location.slice(1).join(".")}: ${issue.message}`,
    );
    throw new ApiError(
      details?.length ? details.join(" · ") : payload.error?.message || "Request failed. Try again.",
      value.status,
      payload.error?.code || "request_failed",
      value.headers.get("X-Correlation-ID"),
    );
  }
  return value;
}

export async function api<T>(path: string, options?: Parameters<typeof apiResponse>[1]): Promise<T> {
  const response = await apiResponse(path, options);
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export function read<K extends GetPath>(path: K, filters?: Filters, signal?: AbortSignal) {
  return api<ReadResult<K>>(apiUrl(path, filters), { signal });
}

export function entityId(value: string) {
  return encodeURIComponent(value);
}

export function safeExternalLink(value: string): string | undefined {
  try {
    const url = new URL(value);
    if (["https:", "http:"].includes(url.protocol) && !url.username && !url.password) return url.href;
  } catch { /* Invalid scraped URLs are displayed as text. */ }
}
