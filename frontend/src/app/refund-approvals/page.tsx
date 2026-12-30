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
  formatMoney, formatTimestamp, getRefundApprovalRequests, OperatorApiError,
  type RefundApprovalRequest,
} from "../../lib/operator-api";

function statusColor(status: string): "success" | "danger" | "warning" | "default" {
  if (status === "approved" || status === "recorded") return "success";
  if (status === "rejected" || status === "expired") return "danger";
  if (status === "pending") return "warning";
  return "default";
}

const columns: OperatorColumn<RefundApprovalRequest>[] = [
  { id: "amount", header: "Refund amount", cell: (row) => <span className="font-semibold tabular-nums">{formatMoney(row.amount, row.currency)}</span>, sortValue: (row) => Number(row.amount) },
  { id: "payment", header: "Payment ID", cell: (row) => <span className="font-mono text-xs">{row.payment_id.slice(0, 8)}…</span>, sortValue: (row) => row.payment_id },
  { id: "channel", header: "Refund channel", cell: (row) => <span className="capitalize">{row.refund_channel.replaceAll("_", " ")}</span>, sortValue: (row) => row.refund_channel },
  { id: "reference", header: "External reference", cell: (row) => <span className="font-mono text-xs">{row.external_reference ?? "—"}</span>, sortValue: (row) => row.external_reference ?? "" },
  { id: "status", header: "Status", cell: (row) => <Chip size="sm" color={statusColor(row.status)} variant="soft">{row.status.toUpperCase()}</Chip>, sortValue: (row) => row.status },
  { id: "requested", header: "Requested", cell: (row) => formatTimestamp(row.requested_at), sortValue: (row) => row.requested_at },
];

function RefundApprovalWorkspace() {
  const [rows, setRows] = useState<RefundApprovalRequest[]>([]);
  const [total, setTotal] = useState(0);
  const [status, setStatus] = useState("pending");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const pageSize = 50;

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const result = await getRefundApprovalRequests({ status, limit: pageSize, offset }, signal);
      setRows(result.items);
      setTotal(result.total);
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "The refund approval queue could not be loaded.");
    } finally {
      if (!signal?.aborted) { setLoading(false); setRefreshing(false); }
    }
  }, [offset, status]);

  useEffect(() => {
    const controller = new AbortController();
    const task = window.setTimeout(() => { void load(controller.signal); }, 0);
    return () => { window.clearTimeout(task); controller.abort(); };
  }, [load]);

  return (
    <div className="app-shell flex">
      <aside className="desktop-sidebar sidebar-gradient sticky top-0 flex h-screen w-[258px] shrink-0 flex-col px-4 py-5 text-white">
        <Link href="/" className="mb-9 flex items-center gap-3 px-2"><span className="grid size-10 place-items-center rounded-xl bg-primary text-lg font-black text-primary-content">R</span><span><span className="block text-[14px] font-extrabold tracking-tight">RADIUS Enterprise</span><span className="mt-1 block text-[9px] font-bold tracking-[.2em] text-slate-400">GLOBAL OPERATIONS</span></span></Link>
        <div className="mb-3 px-3 text-[9px] font-extrabold tracking-[.2em] text-slate-500">WORKSPACE</div>
        <nav aria-label="Primary navigation" className="flex flex-col gap-1">
          <Link href="/" className="sidebar-link">◫ Overview</Link><Link href="/subscribers" className="sidebar-link">◎ Subscribers</Link><Link href="/sessions" className="sidebar-link">⌁ AAA &amp; Sessions</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">BUSINESS</span>
          <Link href="/payment-gateways" className="sidebar-link">↗ Payment gateways</Link><Link href="/payments" className="sidebar-link">৳ Payments</Link><Link href="/refund-approvals" aria-current="page" className="sidebar-link">↩ Refund approvals</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Review queue only. Approve and reject actions are intentionally not exposed in this read-only workspace.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8"><div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / BILLING / REFUND APPROVALS</div><div className="mt-1 text-sm font-bold">Refund approvals</div></div><div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div></header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="BILLING CONTROLS" title="Refund approval queue" description="Review refund requests and their current approval state. Decisions require the separate MFA-protected approval workflow." aside={total.toLocaleString() + " matching requests"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Approval queue unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Refund requests" description="This queue is informational. A request is not a completed refund, and an approved request is not recorded money movement." status={<div className="flex flex-wrap items-center gap-2"><label htmlFor="refund-status" className="text-xs text-base-content/60">Status</label><select id="refund-status" className="rounded-lg border border-default-300 bg-surface px-2 py-1.5 text-xs" value={status} onChange={(event) => { setStatus(event.target.value); setOffset(0); }}><option value="pending">Pending</option><option value="approved">Approved</option><option value="rejected">Rejected</option><option value="expired">Expired</option><option value="recorded">Recorded</option><option value="all">All statuses</option></select><Button size="sm" variant="secondary" isDisabled={refreshing || loading} onPress={() => { setRefreshing(true); void load(); }}>Refresh</Button></div>}>
            <OperatorDataTable rows={rows} columns={columns} getRowId={(row) => row.id} getSearchText={(row) => [row.payment_id,row.refund_channel,row.external_reference,row.reason,row.status].join(" ")} searchPlaceholder="Search payment, reference or reason" loading={loading} emptyTitle="No refund requests" emptyDescription="No requests match the selected status." initialPageSize={10} />
            <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-default-200 pt-4 text-xs text-base-content/60"><span>Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + rows.length, total)} of {total.toLocaleString()}</span><div className="flex gap-2"><Button size="sm" variant="secondary" isDisabled={offset === 0 || loading} onPress={() => setOffset(Math.max(0, offset - pageSize))}>Previous</Button><Button size="sm" variant="secondary" isDisabled={offset + pageSize >= total || loading} onPress={() => setOffset(offset + pageSize)}>Next</Button></div></div>
          </SectionPanel>
        </div>
      </main>
    </div>
  );
}

export default function RefundApprovalsPage() {
  return <OperatorSessionGate><RefundApprovalWorkspace /></OperatorSessionGate>;
}
