import { Providers } from "@/components/providers";
import { Shell } from "@/components/shell";
import { requireUser } from "@/lib/session";

export default async function DashboardLayout({ children }: { children: React.ReactNode }) {
  const account = await requireUser();
  return <Providers user={account} key={account.id}><Shell>{children}</Shell></Providers>;
}
