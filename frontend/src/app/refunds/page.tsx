"use client";

/* eslint-disable react-hooks/set-state-in-effect -- Effects synchronize payment selection with cancellable refund and balance reads. */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../components/operator-account-menu";
import { ThemeToggle } from "../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../components/operator-design-system";
import { OperatorDataTable, type OperatorColumn } from "../../components/operator-data-table";
import {
  formatMoney, formatTimestamp, getOperatorPayments, getPaymentCreditBalance,
  getPaymentRefunds, OperatorApiError, type OperatorPayment,
  type PaymentCreditBalance, type PaymentRefund,
} from "../../lib/operator-api";

const columns: OperatorColumn<OperatorPayment>[] = [
  { id: "number", header: "Payment", cell: (row) => <span className="font-mono text-xs">{row.payment_number}</span>, sortValue: (row) => row.payment_number },
  { id: "amount", header: "Received", cell: (row) => <span className="font-semibold tabular-nums">{formatMoney(row.amount, row.currency)}</span>, sortValue: (row) => Number(row.amount) },
  { id: "channel", header: "Channel", cell: (row) => <span className="capitalize">{row.channel.replaceAll("_", " ")}</span>, sortValue: (row) => row.channel },
  { id: "reference", header: "Reference", cell: (row) => <span className="font-mono text-xs">{row.reference ?? "—"}</span>, sortValue: (row) => row.reference ?? "" },
  { id: "confirmed", header: "Confirmed", cell: (row) => formatTimestamp(row.confirmed_at), sortValue: (row) => row.confirmed_at },
];

function RefundLedgerWorkspace() {
  const [payments, setPayments] = useState<OperatorPayment[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [balance, setBalance] = useState<PaymentCreditBalance | null>(null);
  const [refunds, setRefunds] = useState<PaymentRefund[]>([]);
  const [refundTotal, setRefundTotal] = useState(0);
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

  useEffect(() => {
    const controller = new AbortController();
    void loadPayments(controller.signal);
    return () => controller.abort();
  }, [loadPayments]);

  useEffect(() => {
    if (!selectedId) {
      setBalance(null);
      setRefunds([]);
      setRefundTotal(0);
      return;
    }
    const controller = new AbortController();
    setDetailLoading(true);
    setDetailError(null);
    setBalance(null);
    setRefunds([]);
    setRefundTotal(0);
    Promise.allSettled([
      getPaymentCreditBalance(selectedId, controller.signal),
      getPaymentRefunds(selectedId, { limit: 100, offset: 0 }, controller.signal),
    ]).then(([balanceResult, refundResult]) => {
      if (controller.signal.aborted) return;
      const messages: string[] = [];
      if (balanceResult.status === "fulfilled") setBalance(balanceResult.value);
      else messages.push("The authoritative refunded balance is unavailable.");
      if (refundResult.status === "fulfilled") {
        setRefunds(refundResult.value.items);
        setRefundTotal(refundResult.value.total);
      } else {
        messages.push("Refund history could not be loaded.");
      }
      if (messages.length) setDetailError(messages.join(" "));
    }).finally(() => {
      if (!controller.signal.aborted) setDetailLoading(false);
    });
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
          <Link href="/payment-allocations" className="sidebar-link">↳ Allocations</Link>
          <Link href="/refunds" aria-current="page" className="sidebar-link">↩ Refund ledger</Link>
          <Link href="/refund-approvals" className="sidebar-link">Refund approvals</Link>
          <Link href="/invoices" className="sidebar-link">▤ Invoices</Link>
          <Link href="/reconciliation" className="sidebar-link">⇄ Bank reconciliation</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Read-only record of posted refunds. This workspace does not request approval or issue refunds.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / BILLING / REFUNDS</div><div className="mt-1 text-sm font-bold">Refund ledger</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="BILLING & FINANCE" title="Refund ledger" description="Review immutable refund records linked to confirmed payments. Approval requests and posted refunds are shown separately." aside={refundTotal.toLocaleString() + " refunds for selected payment"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Payment inventory unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Select a payment" description="Choose a payment to inspect its posted refund history and authoritative refunded balance.">
            <OperatorDataTable rows={payments} columns={columns} getRowId={(row) => row.id} getSearchText={(row) => [row.payment_number, row.reference, row.channel].filter(Boolean).join(" ")} searchPlaceholder="Search payment number or reference" loading={loading} emptyTitle="No confirmed payments" emptyDescription="No payment records are available." initialPageSize={10} rowActions={(row) => <Button size="sm" variant={selectedId === row.id ? "primary" : "secondary"} onPress={() => setSelectedId(row.id)}>{selectedId === row.id ? "Selected" : "View refunds"}</Button>} />
          </SectionPanel>
          {selected && <div className="mt-6 space-y-6">
            {detailError && <Alert status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Refund details unavailable</Alert.Title><Alert.Description>{detailError}</Alert.Description></Alert.Content></Alert>}
            <SectionPanel title={selected.payment_number} description={selected.reference ? "Reference: " + selected.reference : "Confirmed payment"}>
              {detailLoading && <p className="text-sm text-base-content/60">Loading authoritative refund records…</p>}
              {balance && <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/60">Payment amount</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(balance.payment_amount, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/60">Allocated</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(balance.allocated_amount, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/60">Refunded</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(balance.refunded_amount, balance.currency)}</div></div>
              </div>}
            </SectionPanel>
            <SectionPanel title="Posted refund history" description="Each row is an immutable refund record and its compensating journal reference. Approval workflow history is available separately in Refund approvals.">
              {refunds.length ? <div className="overflow-x-auto"><table className="w-full min-w-[980px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/55"><th className="px-3 py-3">Refunded at</th><th className="px-3 py-3">Amount</th><th className="px-3 py-3">Channel</th><th className="px-3 py-3">External reference</th><th className="px-3 py-3">Reason</th><th className="px-3 py-3">Recorded by</th><th className="px-3 py-3">Journal</th></tr></thead><tbody>{refunds.map((refund) => <tr key={refund.id} className="border-b border-default-100 align-top"><td className="px-3 py-3 whitespace-nowrap">{formatTimestamp(refund.refunded_at)}</td><td className="px-3 py-3 font-semibold tabular-nums">{formatMoney(refund.amount, refund.currency)}</td><td className="px-3 py-3 capitalize">{refund.refund_channel.replaceAll("_", " ")}</td><td className="px-3 py-3 font-mono text-xs">{refund.external_reference ?? "—"}</td><td className="max-w-[260px] px-3 py-3">{refund.reason}</td><td className="px-3 py-3 font-mono text-xs">{refund.created_by}</td><td className="px-3 py-3 font-mono text-xs">{refund.journal_entry_id}</td></tr>)}</tbody></table></div> : <p className="py-8 text-center text-sm text-base-content/60">{detailLoading ? "Loading refund history…" : "No posted refunds have been recorded for this payment."}</p>}
              <div className="mt-3 border-t border-default-200 pt-3 text-xs text-base-content/55">Showing {refunds.length} of {refundTotal} refunds{refundTotal > refunds.length ? ". The latest 100 records are shown." : "."}</div>
            </SectionPanel>
          </div>}
        </div>
      </main>
    </div>
  );
}

export default function RefundLedgerPage() {
  return <OperatorSessionGate><RefundLedgerWorkspace /></OperatorSessionGate>;
}
