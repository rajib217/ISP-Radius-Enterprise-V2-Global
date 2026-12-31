"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../components/operator-account-menu";
import { ThemeToggle } from "../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../components/operator-design-system";
import { OperatorDataTable, type OperatorColumn } from "../../components/operator-data-table";
import {
  formatMoney, formatTimestamp, getOperatorPayments, getPaymentAllocations,
  getPaymentCreditBalance, OperatorApiError, type OperatorPayment,
  type PaymentAllocation, type PaymentCreditBalance,
} from "../../lib/operator-api";

const columns: OperatorColumn<OperatorPayment>[] = [
  { id: "number", header: "Payment", cell: (row) => <span className="font-mono text-xs">{row.payment_number}</span>, sortValue: (row) => row.payment_number },
  { id: "amount", header: "Received", cell: (row) => <span className="font-semibold tabular-nums">{formatMoney(row.amount, row.currency)}</span>, sortValue: (row) => Number(row.amount) },
  { id: "channel", header: "Channel", cell: (row) => <span className="capitalize">{row.channel.replaceAll("_", " ")}</span>, sortValue: (row) => row.channel },
  { id: "reference", header: "Reference", cell: (row) => <span className="font-mono text-xs">{row.reference ?? "—"}</span>, sortValue: (row) => row.reference ?? "" },
  { id: "confirmed", header: "Confirmed", cell: (row) => formatTimestamp(row.confirmed_at), sortValue: (row) => row.confirmed_at },
];

function AllocationWorkspace() {
  const [payments, setPayments] = useState<OperatorPayment[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [balance, setBalance] = useState<PaymentCreditBalance | null>(null);
  const [allocations, setAllocations] = useState<PaymentAllocation[]>([]);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);

  const selected = useMemo(() => payments.find((item) => item.id === selectedId) ?? null, [payments, selectedId]);

  const loadPayments = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const result = await getOperatorPayments({ limit: 100, offset: 0 }, signal);
      setPayments(result.items);
      setSelectedId((current) => current && result.items.some((item) => item.id === current) ? current : result.items[0]?.id ?? "");
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "Payment records could not be loaded.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, []);

  // The initial fetch is an intentional effect-driven external synchronization.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => {
    const controller = new AbortController();
    void loadPayments(controller.signal);
    return () => controller.abort();
  }, [loadPayments]);

  // Fetch and reset detail state when the selected payment changes.
  // eslint-disable-next-line react-hooks/set-state-in-effect
  useEffect(() => {
    if (!selectedId) { setBalance(null); setAllocations([]); return; }
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError(null);
    Promise.all([
      getPaymentCreditBalance(selectedId, controller.signal),
      getPaymentAllocations(selectedId, { limit: 100, offset: 0 }, controller.signal),
    ]).then(([nextBalance, nextAllocations]) => {
      setBalance(nextBalance);
      setAllocations(nextAllocations.items);
    }).catch((reason: unknown) => {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setDetailError(reason instanceof OperatorApiError ? reason.message : "Allocation history could not be loaded.");
    }).finally(() => { if (!controller.signal.aborted) setDetailLoading(false); });
    return () => controller.abort();
  }, [selectedId]);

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
          <Link href="/payments" className="sidebar-link">৳ Payments</Link>
          <Link href="/invoices" className="sidebar-link">▤ Invoices</Link>
          <Link href="/reconciliation" className="sidebar-link">⇄ Reconciliation</Link>
          <Link href="/payment-allocations" aria-current="page" className="sidebar-link">↳ Allocations</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Read-only view of customer credit and immutable invoice allocations. No financial changes are made here.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / BILLING / ALLOCATIONS</div><div className="mt-1 text-sm font-bold">Payment allocations</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="BILLING & FINANCE" title="Payment allocations" description="Review how confirmed customer payments have been applied to issued invoices, including reversal history." aside={payments.length.toLocaleString() + " recent payments"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Payment inventory unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Select a payment" description="Choose a confirmed payment to inspect its remaining customer credit and invoice allocation history.">
            <OperatorDataTable rows={payments} columns={columns} getRowId={(row) => row.id} getSearchText={(row) => [row.payment_number, row.reference, row.channel].filter(Boolean).join(" ")} searchPlaceholder="Search payment number or reference" loading={loading} emptyTitle="No confirmed payments" emptyDescription="No payment records are available." initialPageSize={10} rowActions={(row) => <Button size="sm" variant={selectedId === row.id ? "primary" : "secondary"} onPress={() => setSelectedId(row.id)}>{selectedId === row.id ? "Selected" : "View"}</Button>} />
          </SectionPanel>
          {selected && <div className="mt-6 space-y-6">
            {detailError && <Alert status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Allocation details unavailable</Alert.Title><Alert.Description>{detailError}</Alert.Description></Alert.Content></Alert>}
            <SectionPanel title={selected.payment_number} description={selected.reference ? "Reference: " + selected.reference : "Confirmed payment"} status={<Button size="sm" variant="secondary" isDisabled={detailLoading} onPress={() => setSelectedId(selected.id)}>Refresh details</Button>}>
              {detailLoading && <p className="text-sm text-base-content/60">Loading authoritative balances…</p>}
              {balance && <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/60">Payment amount</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(balance.payment_amount, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/60">Allocated</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(balance.allocated_amount, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/60">Refunded</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(balance.refunded_amount, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/60">Available customer credit</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(balance.available_credit, balance.currency)}</div></div>
              </div>}
            </SectionPanel>
            <SectionPanel title="Allocation history" description="Original allocation records are immutable. Any corrections appear as separate compensating reversal records.">
              {allocations.length === 0 && !detailLoading ? <p className="py-8 text-center text-sm text-base-content/60">No invoice allocations have been recorded for this payment.</p> : <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/60"><th className="px-3 py-3">Invoice ID</th><th className="px-3 py-3">Allocated</th><th className="px-3 py-3">Reversed</th><th className="px-3 py-3">Remaining</th><th className="px-3 py-3">Reason</th><th className="px-3 py-3">Created</th></tr></thead><tbody>{allocations.map((item) => <tr key={item.id} className="border-b border-default-100 align-top"><td className="px-3 py-3 font-mono text-xs">{item.invoice_id}</td><td className="px-3 py-3 tabular-nums">{formatMoney(item.amount, item.currency)}</td><td className="px-3 py-3 tabular-nums">{formatMoney(item.reversed_amount, item.currency)}</td><td className="px-3 py-3 font-semibold tabular-nums">{formatMoney(item.remaining_amount, item.currency)}</td><td className="max-w-[240px] px-3 py-3">{item.reason}</td><td className="px-3 py-3">{formatTimestamp(item.created_at)}{item.reversals.length > 0 && <div className="mt-2 space-y-1 text-xs text-warning">{item.reversals.map((reversal) => <div key={reversal.id}>Reversal {formatMoney(reversal.amount, item.currency)}: {reversal.reason}</div>)}</div>}</td></tr>)}</tbody></table></div>}
            </SectionPanel>
          </div>}
        </div>
      </main>
    </div>
  );
}

export default function PaymentAllocationsPage() {
  return <OperatorSessionGate><AllocationWorkspace /></OperatorSessionGate>;
}
