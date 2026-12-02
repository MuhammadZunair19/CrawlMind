import { redirect } from "next/navigation";
import { Providers } from "@/components/providers";
import { activeUser } from "@/lib/session";

export default async function AuthLayout({ children }: { children: React.ReactNode }) {
  if (await activeUser()) redirect("/dashboard");
  return <Providers>{children}</Providers>;
}
