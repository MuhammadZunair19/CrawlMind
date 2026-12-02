import { AuthPage } from "@/features/auth";

export const metadata = { title: "Sign in" };
export default async function Login({ searchParams }: { searchParams: Promise<{ registered?: string }> }) {
  return <AuthPage registered={(await searchParams).registered === "1"} />;
}
