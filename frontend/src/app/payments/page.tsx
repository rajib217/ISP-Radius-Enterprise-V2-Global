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
  formatMoney, formatTimestamp, getOperatorPayments, OperatorApiError,
  type OperatorPayment,
} from "../../lib/operator-api";

const columns: OperatorColumn<OperatorPayment>[] = [
  { id: "number", header: "Payment", cell: (row) => <span className="font-mono text-xs">{row.payment_number}</span>, sortValue: (row) => row.payment_number },
  { id: "amount", header: "Amount", cell: (row) => <span className="font-semibold tabular-nums">{formatMoney(row.amount, row.currency)}</span>, sortValue: (row) => Number(row.amount) },
  { id: "channel", header: "Channel", cell: (row) => <span className="capitalize">{row.channel.replaceAll("_", " ")}</span>, sortValue: (row) => row.channel },
  { id: "source", header: "Source", cell: (row) => <span className="capitalize">{row.source_kind.replaceAll("_", " ")}</span>, sortValue: (row) => row.source_kind },
  { id: "reference", header: "Reference", cell: (row) => <span className="font-mono text-xs">{row.reference ?? row.gateway_account_key ?? "—"}</span>, sortValue: (row) => row.reference ?? row.gateway_account_key ?? "" },
  { id: "confirmed", header: "Confirmed at", cell: (row) => formatTimestamp(row.confirmed_at), sortValue: (row) => row.confirmed_at },
];

function PaymentsWorkspace() {
  const [rows, setRows] = useState<OperatorPayment[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [channel, setChannel] = useState("all");
  const [offset, setOffset] = useState(0);
  const pageSize = 50;

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const result = await getOperatorPayments({ channel, limit: pageSize, offset }, signal);
      setRows(result.items);
      setTotal(result.total);
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "The payment ledger could not be loaded.");
    } finally {
      if (!signal?.aborted) { setLoading(false); setRefreshing(false); }
    }
  }, [channel, offset]);

  useEffect(() => {
    const controller = new AbortController();
    const task = window.setTimeout(() => { void load(controller.signal); }, 0);
    return () => { window.clearTimeout(task); controller.abort(); };
  }, [load]);

  function changeChannel(value: string) { setChannel(value); setOffset(0); }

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
          <Link href="/payments" aria-current="page" className="sidebar-link">৳ Payments</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Confirmed payment records only. This workspace does not create, allocate, refund or reverse payments.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / BILLING / PAYMENTS</div><div className="mt-1 text-sm font-bold">Payment ledger</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="BILLING & FINANCE" title="Payments" description="Tenant-scoped confirmed payment records. Amounts are shown from the server's immutable payment values." aside={total.toLocaleString() + " total records"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Payment ledger unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Confirmed payments" description="A confirmed payment is customer credit until separately allocated to an invoice. This list does not imply invoice settlement." status={<div className="flex flex-wrap items-center gap-2"><label htmlFor="payment-channel" className="text-xs text-base-content/60">Channel</label><select id="payment-channel" className="rounded-lg border border-default-300 bg-surface px-2 py-1.5 text-xs" value={channel} onChange={(event) => changeChannel(event.target.value)}><option value="all">All channels</option><option value="cash">Cash</option><option value="bank_transfer">Bank transfer</option><option value="mobile_financial_service">Mobile financial service</option><option value="gateway">Gateway</option></select><Button size="sm" variant="secondary" isDisabled={refreshing || loading} onPress={() => { setRefreshing(true); void load(); }}>Refresh</Button></div>}>
            <OperatorDataTable rows={rows} columns={columns} getRowId={(row) => row.id} getSearchText={(row) => [row.payment_number, row.channel, row.source_kind, row.reference, row.gateway_account_key].filter(Boolean).join(" ")} searchPlaceholder="Search payment number or reference" loading={loading} emptyTitle="No confirmed payments" emptyDescription="No payment records match this channel filter." initialPageSize={10} />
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

export default function PaymentsPage() {
  return <OperatorSessionGate><PaymentsWorkspace /></OperatorSessionGate>;
}
