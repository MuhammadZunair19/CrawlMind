import { backendUrl } from "@/lib/backend";

export const dynamic = "force-dynamic";
const maxRequestBytes = 512 * 1024;
const requestHeaders = ["accept", "content-type", "cookie", "origin", "x-csrf-token", "x-correlation-id", "idempotency-key"];
const responseHeaders = ["content-type", "content-disposition", "x-correlation-id", "retry-after"];

function error(status: number, code: string, message: string) {
  return Response.json({ error: { code, message } }, { status, headers: { "cache-control": "no-store" } });
}

async function readBody(request: Request): Promise<ArrayBuffer | undefined> {
  if (!request.body) return;
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let bytes = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      bytes += value.length;
      if (bytes > maxRequestBytes) {
        await reader.cancel();
        throw new RangeError("Request body exceeds the limit");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const body = new Uint8Array(bytes);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.length;
  }
  return body.buffer;
}

async function relay(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[a-zA-Z0-9_-]{1,200}$/.test(segment))) {
    return error(404, "not_found", "Route was not found");
  }
  const destination = backendUrl(`/api/v1/${path.join("/")}`);
  destination.search = new URL(request.url).search;
  const headers = new Headers();
  for (const name of requestHeaders) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  try {
    const upstream = await fetch(destination, {
      method: request.method,
      headers,
      body: await readBody(request),
      redirect: "manual",
      cache: "no-store",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(310_000)]),
    });
    const result = new Headers({ "cache-control": "no-store", "x-content-type-options": "nosniff" });
    for (const name of responseHeaders) {
      const value = upstream.headers.get(name);
      if (value) result.set(name, value);
    }
    for (const cookie of upstream.headers.getSetCookie()) result.append("set-cookie", cookie);
    return new Response(upstream.body, { status: upstream.status, headers: result });
  } catch (cause) {
    if (cause instanceof RangeError) return error(413, "body_too_large", "Request body exceeds the limit");
    return error(503, "backend_unavailable", "The API could not be reached. Try again shortly.");
  }
}

export const GET = relay;
export const POST = relay;
export const PATCH = relay;
export const DELETE = relay;
