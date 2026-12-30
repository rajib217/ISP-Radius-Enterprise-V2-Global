"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../components/operator-account-menu";
import { ThemeToggle } from "../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../components/operator-design-system";
import { OperatorDataTable, type OperatorColumn } from "../../components/operator-data-table";
import {
  formatMoney, formatTimestamp, getOperatorInvoices, OperatorApiError,
  type OperatorInvoiceSummary,
} from "../../lib/operator-api";

const columns: OperatorColumn<OperatorInvoiceSummary>[] = [
  { id: "number", header: "Invoice", cell: (row) => <Link href={"/invoices/" + row.id} className="font-mono text-xs font-semibold text-primary hover:underline">{row.invoice_number ?? "Draft invoice"}</Link>, sortValue: (row) => row.invoice_number ?? "" },
  { id: "customer", header: "Subscriber", cell: (row) => <div><div className="font-semibold">{row.customer_name}</div><div className="font-mono text-xs text-base-content/55">{row.customer_username}</div></div>, sortValue: (row) => row.customer_name },
  { id: "total", header: "Total", cell: (row) => <span className="font-semibold tabular-nums">{formatMoney(row.total, row.currency)}</span>, sortValue: (row) => Number(row.total) },
  { id: "status", header: "Status", cell: (row) => <Chip size="sm" color={row.status === "issued" ? "success" : row.status === "void" ? "warning" : "default"} variant="soft">{row.status.toUpperCase()}</Chip>, sortValue: (row) => row.status },
  { id: "issue", header: "Issue date", cell: (row) => row.issue_date ?? "Not issued", sortValue: (row) => row.issue_date ?? "" },
  { id: "due", header: "Due date", cell: (row) => row.due_date, sortValue: (row) => row.due_date },
  { id: "created", header: "Created", cell: (row) => formatTimestamp(row.created_at), sortValue: (row) => row.created_at },
];

function InvoicesWorkspace() {
  const [rows, setRows] = useState<OperatorInvoiceSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState("all");
  const [offset, setOffset] = useState(0);
  const pageSize = 50;

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const result = await getOperatorInvoices({ status, limit: pageSize, offset }, signal);
      setRows(result.items);
      setTotal(result.total);
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "The invoice register could not be loaded.");
    } finally {
      if (!signal?.aborted) { setLoading(false); setRefreshing(false); }
    }
  }, [status, offset]);

  useEffect(() => {
    const controller = new AbortController();
    const task = window.setTimeout(() => { void load(controller.signal); }, 0);
    return () => { window.clearTimeout(task); controller.abort(); };
  }, [load]);

  function changeStatus(value: string) { setStatus(value); setOffset(0); }

  return (
    <div className="app-shell flex">
      <aside className="desktop-sidebar sidebar-gradient sticky top-0 flex h-screen w-[258px] shrink-0 flex-col px-4 py-5 text-white">
        <Link href="/" className="mb-9 flex items-center gap-3 px-2">
          <span className="grid size-10 place-items-center rounded-xl bg-primary text-lg font-black text-primary-content">R</span>
          <span><span className="block text-[14px] font-extrabold tracking-tight">RADIUS Enterprise</span><span className="mt-1 block text-[9px] font-bold tracking-[.2em] text-slate-400">GLOBAL OPERATIONS</span></span>
        </Link>
        <div className="mb-3 px-3 text-[9px] font-extrabold tracking-[.2em] text-slate-500">WORKSPACE</div>
        <nav aria-label="Primary navigation" className="flex flex-col gap-1">
          <Link href="/" className="sidebar-link">◫ Overview</Link>
          <Link href="/subscribers" className="sidebar-link">◎ Subscribers</Link>
          <Link href="/sessions" className="sidebar-link">⌁ AAA &amp; Sessions</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">BUSINESS</span>
          <Link href="/payment-gateways" className="sidebar-link">↗ Payment gateways</Link>
          <Link href="/payments" className="sidebar-link">৳ Payments</Link>
          <Link href="/invoices" aria-current="page" className="sidebar-link">▤ Invoices</Link>
          <Link href="/refund-approvals" className="sidebar-link">↩ Refund approvals</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Invoice register is read-only. Draft creation, issue and void actions remain outside this workspace.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / BILLING / INVOICES</div><div className="mt-1 text-sm font-bold">Invoice register</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="BILLING & FINANCE" title="Invoices" description="Tenant-scoped invoice records and immutable billing snapshots. Open an invoice to inspect its line items or export its PDF." aside={total.toLocaleString() + " total records"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Invoice register unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Invoice records" description="Draft, issued and void invoices remain visible in the permanent billing history." status={<div className="flex flex-wrap items-center gap-2"><label htmlFor="invoice-status" className="text-xs text-base-content/60">Status</label><select id="invoice-status" className="rounded-lg border border-default-300 bg-surface px-2 py-1.5 text-xs" value={status} onChange={(event) => changeStatus(event.target.value)}><option value="all">All statuses</option><option value="draft">Draft</option><option value="issued">Issued</option><option value="void">Void</option></select><Button size="sm" variant="secondary" isDisabled={refreshing || loading} onPress={() => { setRefreshing(true); void load(); }}>Refresh</Button></div>}>
            <OperatorDataTable rows={rows} columns={columns} getRowId={(row) => row.id} getSearchText={(row) => [row.invoice_number, row.customer_name, row.customer_username, row.status].filter(Boolean).join(" ")} searchPlaceholder="Search invoice number or subscriber" loading={loading} emptyTitle="No invoices found" emptyDescription="No invoice records match this status filter." initialPageSize={10} />
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-default-200 pt-4 text-xs text-base-content/60">
              <span>Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + rows.length, total)} of {total.toLocaleString()}</span>
              <div className="flex gap-2"><Button size="sm" variant="secondary" isDisabled={offset === 0 || loading} onPress={() => setOffset(Math.max(0, offset - pageSize))}>Previous</Button><Button size="sm" variant="secondary" isDisabled={offset + pageSize >= total || loading} onPress={() => setOffset(offset + pageSize)}>Next</Button></div>
            </div>
          </SectionPanel>
        </div>
      </main>
    </div>
  );
}

export default function InvoicesPage() {
  return <OperatorSessionGate><InvoicesWorkspace /></OperatorSessionGate>;
}
