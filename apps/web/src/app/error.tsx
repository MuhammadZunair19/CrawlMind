"use client";

import { Button } from "@/components/ui";

export default function AppError({ reset }: { reset: () => void }) {
  return <main className="error-page"><h1>The workspace could not load</h1>
    <p>Check that the API is ready and try again.</p><Button onClick={reset}>Try again</Button></main>;
}
