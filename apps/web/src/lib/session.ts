import { cache } from "react";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import type { Schema } from "./api";
import { backendUrl } from "./backend";

export const activeUser = cache(async (): Promise<Schema<"UserView"> | null> => {
  const token = (await cookies()).get("crawlmind_session");
  if (!token) return null;
  const response = await fetch(backendUrl("/api/v1/auth/me"), {
    cache: "no-store",
    signal: AbortSignal.timeout(4000),
    headers: { Cookie: `crawlmind_session=${encodeURIComponent(token.value)}` },
  });
  if (response.status === 401) return null;
  if (!response.ok) throw new Error("Could not load the account session");
  return await response.json();
});

export async function requireUser() {
  const user = await activeUser();
  if (!user) redirect("/login");
  return user;
}
