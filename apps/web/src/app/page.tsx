import { redirect } from "next/navigation";
import { activeUser } from "@/lib/session";

export default async function Home() {
  redirect(await activeUser() ? "/dashboard" : "/login");
}
