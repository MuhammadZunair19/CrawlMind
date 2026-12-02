import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Providers } from "@/components/providers";
import { Action, DataTable, Empty, Failure, Field, Loading } from "@/components/ui";
import { ApiError, apiUrl, safeExternalLink } from "@/lib/api";
import { websiteSchema } from "@/features/job-wizard";
import { SelectorComparison } from "@/features/recovery";

describe("request and form validation", () => {
  it("keeps the name of a select stable when its value changes", () => {
    render(<Field label="Data type" hint="Choose a type"><select defaultValue="number"><option value="number">Number</option></select></Field>);
    expect(screen.getByRole("combobox", { name: /^Data type$/ })).toHaveAccessibleDescription("Choose a type");
  });

  it("serializes active filters and blocks unsafe extracted destinations", () => {
    expect(apiUrl("/api/v1/records", { search: "a & b", disabled: false, absent: "", ignored: null })).toBe("/api/v1/records?search=a+%26+b&disabled=false");
    expect(safeExternalLink("javascript:alert('x')")).toBeUndefined();
    expect(safeExternalLink("https://user@example.com")).toBeUndefined();
    expect(websiteSchema.safeParse({ name: " ", url: "https://example.com" }).success).toBe(false);
    expect(websiteSchema.safeParse({ name: "Fixture", url: "https://example.com/catalog" }).success).toBe(true);
  });

  it("renders loading, empty, and structured API errors accessibly", () => {
    render(<><Loading /><Empty title="No executions in this period" /><Failure error={new ApiError("Session verification failed", 403, "invalid_csrf", "ref-42")} /></>);
    expect(screen.getByRole("status", { name: "Loading" })).toBeVisible();
    expect(screen.getByText("No executions in this period")).toBeVisible();
    expect(screen.getByRole("alert")).toHaveTextContent("Reference ref-42");
  });
});

describe("review controls", () => {
  it("requires confirmation and presents a stale proposal error", async () => {
    const approve = vi.fn().mockRejectedValue(new ApiError("Configuration changed", 409, "conflict", null));
    render(<Providers><Action title="Approve candidate" confirmation="Create an immutable configuration version." invoke={approve} /></Providers>);
    fireEvent.click(screen.getByRole("button", { name: "Approve candidate" }));
    expect(approve).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog")).toBeVisible();
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("Configuration changed"));
    expect(approve).toHaveBeenCalledTimes(1);
  });

  it("displays independent recovery evidence and treats selector text as data", () => {
    const candidate = {
      plan: { fields: [{ field: "price", selector: "[data-testid=price]", kind: "css" as const }] },
      generation_method: "deterministic", score_breakdown: { semantic_identity: 0.9 },
      validation_score: 0.91, evidence_summary: { records: 2, independent_samples: 1 },
    };
    render(<SelectorComparison originalSelectors={{ price: ".price" }} candidate={candidate} />);
    expect(screen.getByText(".price")).toBeVisible();
    expect(screen.getByText("[data-testid=price]")).toBeVisible();
    expect(screen.getByText("91 / 100")).toBeVisible();
  });

  it("renders TanStack table results and an empty state", () => {
    const columns = [{ header: "Name", accessorKey: "name" }];
    const result = render(<DataTable items={[{ name: "Catalog" }]} columns={columns} />);
    expect(screen.getByRole("columnheader", { name: "Name" })).toBeVisible();
    expect(screen.getByRole("cell", { name: "Catalog" })).toBeVisible();
    result.rerender(<DataTable items={[]} columns={columns} />);
    expect(screen.getByText("No matching results")).toBeVisible();
  });
});
