"use client";

import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createContext, useContext, useState, type ReactNode } from "react";
import { Toaster } from "sonner";
import { ApiError, type Schema } from "@/lib/api";

const Account = createContext<Schema<"UserView"> | null>(null);

function onRequestError(error: Error) {
  if (error instanceof ApiError && error.code === "authentication_required" && !window.location.pathname.startsWith("/login")) {
    window.location.replace("/login");
  }
}

export function Providers({ user = null, children }: { user?: Schema<"UserView"> | null; children: ReactNode }) {
  const [cache] = useState(() => new QueryClient({
    queryCache: new QueryCache({ onError: onRequestError }),
    mutationCache: new MutationCache({ onError: onRequestError }),
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        retry: (attempt, error) => attempt < 2 && (!(error instanceof ApiError) || error.status >= 500),
      },
    },
  }));
  return <QueryClientProvider client={cache}><Account.Provider value={user}>{children}</Account.Provider><Toaster richColors position="bottom-right" /></QueryClientProvider>;
}

export function useAccount() {
  const account = useContext(Account);
  if (!account) throw new Error("An authenticated account is required");
  return account;
}

export function useTime() {
  const { timezone } = useAccount();
  return (value: string | null | undefined, dateOnly = false) =>
    value ? new Intl.DateTimeFormat("en", {
      timeZone: timezone, dateStyle: "medium", ...(dateOnly ? {} : { timeStyle: "short" }),
    }).format(new Date(value)) : "—";
}
