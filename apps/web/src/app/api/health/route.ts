import { backendUrl } from "@/lib/backend";

export const dynamic = "force-dynamic";

export async function GET() {
  const status = await fetch(backendUrl("/api/v1/health/ready"), {
    cache: "no-store", signal: AbortSignal.timeout(3500),
  }).then((result) => result.ok, () => false);
  return Response.json({ status: status ? "ready" : "unavailable" }, {
    status: status ? 200 : 503, headers: { "cache-control": "no-store" },
  });
}
