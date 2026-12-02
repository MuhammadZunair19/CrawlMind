export function backendUrl(path: string) {
  const configured = process.env.CRAWLMIND_INTERNAL_API_URL || "http://127.0.0.1:8000";
  const origin = new URL(configured);
  if (!["http:", "https:"].includes(origin.protocol) || origin.username || origin.password || origin.pathname !== "/" || origin.search || origin.hash) {
    throw new Error("Configure CRAWLMIND_INTERNAL_API_URL as an HTTP(S) origin");
  }
  return new URL(path, origin);
}
