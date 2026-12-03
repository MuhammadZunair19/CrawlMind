"use client";

import * as Dialog from "@radix-ui/react-dialog";
import { cva } from "class-variance-authority";
import { flexRender, getCoreRowModel, useReactTable, type ColumnDef } from "@tanstack/react-table";
import { AlertCircle, ChevronLeft, ChevronRight, Inbox, LoaderCircle, X } from "lucide-react";
import { Children, cloneElement, isValidElement, useId, useState, type ComponentProps, type ReactElement, type ReactNode } from "react";
import { useMutation, useQuery, useQueryClient, type Query } from "@tanstack/react-query";
import { toast } from "sonner";
import { ApiError, api, apiUrl, type Filters } from "@/lib/api";

const button = cva("button", {
  variants: { variant: { primary: "button-primary", secondary: "button-secondary", ghost: "button-ghost", danger: "button-danger" } },
  defaultVariants: { variant: "primary" },
});

export function Button({ variant, className, type = "button", ...props }: ComponentProps<"button"> & {
  variant?: "primary" | "secondary" | "ghost" | "danger";
}) {
  return <button className={button({ variant, className })} type={type} {...props} />;
}

export function Section({ title, children, right }: { title: string; children: ReactNode; right?: ReactNode }) {
  return <section className="panel"><div className="panel-title"><h2>{title}</h2>{right}</div>{children}</section>;
}

export function Heading({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return <header className="page-heading"><div><h1>{title}</h1>{description && <p>{description}</p>}</div>{actions && <div className="actions">{actions}</div>}</header>;
}

export function Status({ value }: { value: string }) {
  const tone = ["succeeded", "recovered", "enabled", "ready", "online", "created", "coalesced", "healthy", "success", "delivered", "added"].includes(value)
    ? "positive" : ["failed", "offline", "unavailable", "denied"].includes(value)
      ? "negative" : ["retrying", "awaiting_approval", "queued", "pending", "verifying", "running", "analyzing", "approval_queued", "ai_queued", "waiting", "sending", "outcome_unknown", "partially_succeeded"].includes(value)
        ? "attention" : "neutral";
  return <span className="status" data-tone={tone}><span aria-hidden="true" />{label(value)}</span>;
}

export function label(value: string) {
  return value.replaceAll("_", " ").replace(/^\w/, (char) => char.toUpperCase());
}

export function Loading() {
  return <div className="panel skeleton" role="status" aria-label="Loading"><span /><span /><span /></div>;
}

export function Empty({ title = "Nothing to show yet", description, children }: { title?: string; description?: string; children?: ReactNode }) {
  return <div className="empty"><Inbox aria-hidden="true" size={27} /><strong>{title}</strong>{description && <p>{description}</p>}{children}</div>;
}

export function Failure({ error, retry }: { error: Error; retry?: () => void }) {
  return <div className="failure" role="alert"><AlertCircle aria-hidden="true" size={18} /><div><strong>{error.message}</strong>
    {error instanceof ApiError && error.correlation && <p>Reference {error.correlation}</p>}</div>
    {retry && <Button variant="secondary" onClick={retry}>Retry</Button>}</div>;
}

export function Field({ label: title, hint, children }: { label: string; children: ReactNode; hint?: string }) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  return <label className="field"><span id={id}>{title}</span>
    {Children.map(children, (child) => {
      if (!isValidElement(child) || typeof child.type !== "string" || !["input", "select", "textarea"].includes(child.type)) return child;
      return cloneElement(child as ReactElement<{ "aria-labelledby"?: string; "aria-describedby"?: string }>, {
        "aria-labelledby": id, "aria-describedby": hintId,
      });
    })}
    {hint && <small id={hintId}>{hint}</small>}
  </label>;
}

export function Json({ value }: { value: unknown }) {
  return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
}

export function Popup({ open, onOpenChange, title, description, children }: {
  open: boolean; onOpenChange: (open: boolean) => void; title: string; description?: string; children: ReactNode;
}) {
  return <Dialog.Root open={open} onOpenChange={onOpenChange}>
    <Dialog.Portal><Dialog.Overlay className="dialog-overlay" />
      <Dialog.Content className="dialog">
        <div className="dialog-heading"><Dialog.Title>{title}</Dialog.Title>
          <Dialog.Close asChild><Button variant="ghost" aria-label="Close"><X size={19} /></Button></Dialog.Close></div>
        {description ? <Dialog.Description>{description}</Dialog.Description> : <Dialog.Description className="sr-only">{title}</Dialog.Description>}
        {children}
      </Dialog.Content></Dialog.Portal>
  </Dialog.Root>;
}

export function Action({ title, confirmation, successMessage, invoke, variant = "secondary", disabled, onSuccess }: {
  title: string; confirmation?: string; successMessage?: string; invoke: () => Promise<unknown>;
  variant?: "primary" | "secondary" | "ghost" | "danger"; disabled?: boolean; onSuccess?: (value: unknown) => void;
}) {
  const cache = useQueryClient();
  const [open, setOpen] = useState(false);
  const mutation = useMutation({
    mutationFn: invoke,
    onSuccess(value) {
      setOpen(false);
      toast.success(successMessage ?? "Request completed");
      void cache.invalidateQueries();
      onSuccess?.(value);
    },
    onError(error) { if (!confirmation) toast.error(error.message); },
  });
  return <>
    <Button variant={variant} aria-busy={mutation.isPending} disabled={disabled || mutation.isPending}
      onClick={() => confirmation ? setOpen(true) : mutation.mutate()}>{title}</Button>
    {confirmation && <Popup open={open} onOpenChange={(value) => { setOpen(value); if (!value) mutation.reset(); }}
      title={title} description={confirmation}>
      {mutation.error && <Failure error={mutation.error} />}
      <div className="actions dialog-actions"><Button variant="secondary" onClick={() => setOpen(false)}>Cancel</Button>
        <Button variant={variant} disabled={mutation.isPending} onClick={() => mutation.mutate()}>
          {mutation.isPending && <LoaderCircle className="animate-spin" size={15} />} Confirm
        </Button></div>
    </Popup>}
  </>;
}

export function DataTable<T>({ items, columns, empty = "No matching results" }: {
  items: T[]; columns: ColumnDef<T>[]; empty?: string;
}) {
  // TanStack Table's function return values are managed through its instance.
  // eslint-disable-next-line react-hooks/incompatible-library
  const table = useReactTable({ data: items, columns, getCoreRowModel: getCoreRowModel() });
  if (!items.length) return <Empty title={empty} />;
  return <div className="table-scroll" tabIndex={0} aria-label="Scrollable results"><table>
    <thead>{table.getHeaderGroups().map((group) => <tr key={group.id}>{group.headers.map((header) =>
      <th key={header.id} scope="col">{flexRender(header.column.columnDef.header, header.getContext())}</th>)}</tr>)}</thead>
    <tbody>{table.getRowModel().rows.map((row) => <tr key={row.id}>{row.getVisibleCells().map((cell) =>
      <td key={cell.id}>{flexRender(cell.column.columnDef.cell, cell.getContext())}</td>)}</tr>)}</tbody>
  </table></div>;
}

export function Pagination({ page, onPage, total, perPage, items }: {
  page: number; onPage: (page: number) => void; total?: number; perPage: number; items: number;
}) {
  return <div className="pagination"><span>{total === undefined ? `Page ${page}` : `${total} result${total === 1 ? "" : "s"} · Page ${page}`}</span>
    <div className="actions"><Button aria-label="Previous page" variant="secondary" disabled={page <= 1} onClick={() => onPage(page - 1)}><ChevronLeft size={16} /></Button>
      <Button aria-label="Next page" variant="secondary" disabled={total !== undefined ? page * perPage >= total : items < perPage}
        onClick={() => onPage(page + 1)}><ChevronRight size={16} /></Button></div></div>;
}

export const activeRun = (state: string) => ["pending", "queued", "running", "retrying"].includes(state);
export const activeRecovery = (state: string) => ["queued", "ai_queued", "analyzing", "approval_queued", "verifying"].includes(state);

export function useResource<T>(path: string, filters?: Filters, poll?: number | ((data: T) => boolean), enabled = true) {
  return useQuery({
    queryKey: [path, filters],
    queryFn: ({ signal }) => api<T>(apiUrl(path, filters), { signal }),
    enabled,
    refetchInterval: (query: Query<T>) => {
      if (query.state.status === "error") return Math.min(30_000, 4000 * 2 ** query.state.fetchFailureCount);
      if (typeof poll === "number") return poll;
      return poll && query.state.data !== undefined && poll(query.state.data) ? 2500 : false;
    },
    refetchIntervalInBackground: false,
  });
}

export function Result<T>({ resource, children }: {
  resource: { data: T | undefined; isPending: boolean; error: Error | null; refetch: () => unknown };
  children: (data: T) => ReactNode;
}) {
  if (resource.isPending) return <Loading />;
  if (resource.error) return <Failure error={resource.error} retry={() => void resource.refetch()} />;
  return resource.data === undefined ? <Empty /> : children(resource.data);
}
