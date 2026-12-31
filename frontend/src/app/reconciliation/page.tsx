"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../components/operator-account-menu";
import { ThemeToggle } from "../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../components/operator-design-system";
import {
  formatMoney, formatTimestamp, getReconciliationBatches, getReconciliationLines,
  getReconciliationReport, getReconciliationMatchEvents, OperatorApiError,
  type ReconciliationBatch, type ReconciliationLine, type ReconciliationMatchEvent,
  type ReconciliationReport,
} from "../../lib/operator-api";

function ReconciliationWorkspace() {
  const [batches, setBatches] = useState<ReconciliationBatch[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [selectedId, setSelectedId] = useState("");
  const [report, setReport] = useState<ReconciliationReport | null>(null);
  const [lines, setLines] = useState<ReconciliationLine[]>([]);
  const [lineTotal, setLineTotal] = useState(0);
  const [matchEvents, setMatchEvents] = useState<ReconciliationMatchEvent[]>([]);
  const [matchEventTotal, setMatchEventTotal] = useState(0);
  const [matchEventError, setMatchEventError] = useState("");
  const [lineOffset, setLineOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [error, setError] = useState("");
  const pageSize = 50;

  const loadBatches = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError("");
    try {
      const result = await getReconciliationBatches({ limit: pageSize, offset }, signal);
      setBatches(result.items);
      setTotal(result.total);
      if (!selectedId && result.items[0]) setSelectedId(result.items[0].id);
      if (selectedId && !result.items.some(item => item.id === selectedId) && offset === 0) setSelectedId(result.items[0]?.id ?? "");
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "Reconciliation batches could not be loaded.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [offset, selectedId]);

  useEffect(() => {
    const controller = new AbortController();
    const task = window.setTimeout(() => { void loadBatches(controller.signal); }, 0);
    return () => { window.clearTimeout(task); controller.abort(); };
  }, [loadBatches]);

  const loadDetail = useCallback(async (signal?: AbortSignal) => {
    if (!selectedId) { setReport(null); setLines([]); setMatchEvents([]); setMatchEventTotal(0); setMatchEventError(""); return; }
    setDetailLoading(true);
    setMatchEvents([]);
    setMatchEventTotal(0);
    setMatchEventError("");
    try {
      const [summary, linePage] = await Promise.all([
        getReconciliationReport(selectedId, signal),
        getReconciliationLines(selectedId, { limit: 100, offset: lineOffset }, signal),
      ]);
      setReport(summary);
      setLines(linePage.items);
      setLineTotal(linePage.total);
      try {
        const eventPage = await getReconciliationMatchEvents(selectedId, { limit: 100, offset: 0 }, signal);
        setMatchEvents(eventPage.items);
        setMatchEventTotal(eventPage.total);
      } catch (reason) {
        if (reason instanceof DOMException && reason.name === "AbortError") return;
        setMatchEventError(reason instanceof OperatorApiError ? reason.message : "Matching activity could not be loaded.");
      }
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "Reconciliation details could not be loaded.");
    } finally {
      if (!signal?.aborted) setDetailLoading(false);
    }
  }, [lineOffset, selectedId]);

  useEffect(() => {
    const controller = new AbortController();
    const task = window.setTimeout(() => { void loadDetail(controller.signal); }, 0);
    return () => { window.clearTimeout(task); controller.abort(); };
  }, [loadDetail]);

  return (
    <div className="app-shell flex">
      <aside className="desktop-sidebar sidebar-gradient sticky top-0 flex h-screen w-[258px] shrink-0 flex-col px-4 py-5 text-white">
        <Link href="/" className="mb-9 flex items-center gap-3 px-2"><span className="grid size-10 place-items-center rounded-xl bg-primary text-lg font-black text-primary-content">R</span><span><span className="block text-[14px] font-extrabold tracking-tight">RADIUS Enterprise</span><span className="mt-1 block text-[9px] font-bold tracking-[.2em] text-slate-400">GLOBAL OPERATIONS</span></span></Link>
        <div className="mb-3 px-3 text-[9px] font-extrabold tracking-[.2em] text-slate-500">WORKSPACE</div>
        <nav aria-label="Primary navigation" className="flex flex-col gap-1">
          <Link href="/" className="sidebar-link">◫ Overview</Link><Link href="/subscribers" className="sidebar-link">◎ Subscribers</Link><Link href="/sessions" className="sidebar-link">⌁ AAA &amp; Sessions</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">BUSINESS</span>
          <Link href="/payment-gateways" className="sidebar-link">↗ Payment gateways</Link><Link href="/payments" className="sidebar-link">৳ Payments</Link><Link href="/refund-approvals" className="sidebar-link">↩ Refund approvals</Link><Link href="/reconciliation" aria-current="page" className="sidebar-link">⇄ Bank reconciliation</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Read-only review of imported bank statement batches. Matching and closing remain in the separately authorized workflow.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8"><div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / BILLING / RECONCILIATION</div><div className="mt-1 text-sm font-bold">Bank statement reconciliation</div></div><div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div></header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="BILLING CONTROLS" title="Bank reconciliation" description="Review imported settlement statements, matched payments and refunds, and outstanding exceptions." aside={total.toLocaleString() + " statement batches"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Reconciliation data unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Imported statements" description="Batch totals and matching status are sourced from tenant-scoped accounting records.">
            {batches.length ? <div className="overflow-x-auto"><table className="w-full min-w-[780px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/55"><th className="px-3 py-3">Statement</th><th className="px-3 py-3">Period</th><th className="px-3 py-3">Lines</th><th className="px-3 py-3 text-right">Credits</th><th className="px-3 py-3 text-right">Debits</th><th className="px-3 py-3">Status</th></tr></thead><tbody>{batches.map(batch => <tr key={batch.id} className={selectedId === batch.id ? "border-b border-default-100 bg-primary/5" : "border-b border-default-100"}><td className="px-3 py-3"><button type="button" onClick={() => { setSelectedId(batch.id); setLineOffset(0); }} className="text-left font-semibold text-primary hover:underline">{batch.source_file_name}</button><div className="mt-1 font-mono text-[10px] text-base-content/50">{batch.id}</div><div className="mt-1 text-[10px] text-base-content/50">{formatTimestamp(batch.imported_at)}</div></td><td className="px-3 py-3 text-xs">{batch.period_start} to {batch.period_end}<div className="text-base-content/50">{batch.currency}</div></td><td className="px-3 py-3 tabular-nums">{batch.line_count}</td><td className="px-3 py-3 text-right tabular-nums">{formatMoney(batch.credit_total, batch.currency)}</td><td className="px-3 py-3 text-right tabular-nums">{formatMoney(batch.debit_total, batch.currency)}</td><td className="px-3 py-3"><Chip size="sm" color={batch.status === "reconciled" ? "success" : "warning"} variant="soft">{batch.status.toUpperCase()}</Chip></td></tr>)}</tbody></table></div> : <p className="py-8 text-sm text-base-content/55">{loading ? "Loading statement batches…" : "No bank statement batches have been imported for this tenant."}</p>}
            <div className="mt-4 flex items-center justify-between border-t border-default-200 pt-4 text-xs text-base-content/55"><span>Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + batches.length, total)} of {total}</span><div className="flex gap-2"><Button size="sm" variant="secondary" isDisabled={offset === 0 || loading} onPress={() => setOffset(v => Math.max(0, v - pageSize))}>Previous</Button><Button size="sm" variant="secondary" isDisabled={offset + pageSize >= total || loading} onPress={() => setOffset(v => v + pageSize)}>Next</Button></div></div>
          </SectionPanel>
          {report && <div className="mt-5">
            <SectionPanel title="Reconciliation position" description={report.batch.source_file_name + " · " + report.batch.period_start + " to " + report.batch.period_end}>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                {[{label:"Statement lines",value:report.summary.line_count.toLocaleString()},{label:"Matched",value:report.summary.matched_count.toLocaleString()},{label:"Unmatched",value:report.summary.unmatched_count.toLocaleString()},{label:"Batch status",value:report.batch.status.toUpperCase()}].map(item => <div key={item.label} className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">{item.label}</div><div className="mt-2 text-xl font-bold tabular-nums">{item.value}</div></div>)}
              </div>
              <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                {[{label:"Statement credits",value:report.summary.credit_total},{label:"Matched credits",value:report.summary.matched_credit_total},{label:"Unmatched credits",value:report.summary.unmatched_credit_total},{label:"Statement debits",value:report.summary.debit_total},{label:"Matched debits",value:report.summary.matched_debit_total},{label:"Unmatched debits",value:report.summary.unmatched_debit_total}].map(item => <div key={item.label} className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">{item.label}</div><div className="mt-2 text-base font-bold tabular-nums">{formatMoney(item.value, report.batch.currency)}</div></div>)}
              </div>
            </SectionPanel>
            <div className="mt-5"><SectionPanel title="Statement lines" description="Matched and unmatched bank movements. No matching action is available in this review screen.">
              {lines.length ? <div className="overflow-x-auto"><table className="w-full min-w-[820px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/55"><th className="px-3 py-3">Line</th><th className="px-3 py-3">Date / reference</th><th className="px-3 py-3">Direction</th><th className="px-3 py-3 text-right">Amount</th><th className="px-3 py-3">Match</th><th className="px-3 py-3">Source</th></tr></thead><tbody>{lines.map(line => <tr key={line.id} className="border-b border-default-100"><td className="px-3 py-3 tabular-nums">{line.line_number}</td><td className="px-3 py-3"><div>{line.transaction_date}</div><div className="font-mono text-xs text-base-content/50">{line.reference ?? line.external_transaction_id ?? "No reference"}</div>{line.description && <div className="text-xs text-base-content/50">{line.description}</div>}</td><td className="px-3 py-3 capitalize">{line.direction}</td><td className="px-3 py-3 text-right font-semibold tabular-nums">{formatMoney(line.amount, line.currency)}</td><td className="px-3 py-3"><Chip size="sm" color={line.match_status === "matched" ? "success" : "warning"} variant="soft">{line.match_status ?? "UNMATCHED"}</Chip></td><td className="px-3 py-3 text-xs">{line.source_type ?? "—"}<div className="font-mono text-[10px] text-base-content/50">{line.payment_id ?? line.refund_id ?? "—"}</div></td></tr>)}</tbody></table></div> : <p className="py-6 text-sm text-base-content/55">{detailLoading ? "Loading statement lines…" : "No statement lines."}</p>}
              <div className="mt-4 flex items-center justify-between border-t border-default-200 pt-4 text-xs text-base-content/55"><span>Showing {lines.length} of {lineTotal}</span><div className="flex gap-2"><Button size="sm" variant="secondary" isDisabled={lineOffset === 0 || detailLoading} onPress={() => setLineOffset(v => Math.max(0, v - 100))}>Previous</Button><Button size="sm" variant="secondary" isDisabled={lineOffset + lines.length >= lineTotal || detailLoading} onPress={() => setLineOffset(v => v + 100)}>Next</Button></div></div>
            </SectionPanel></div>
            <div className="mt-5">
              <SectionPanel title="Matching activity history" description="Append-only record of manual matches, automatic matches and reversals for this statement batch.">
                {matchEventError ? <p className="py-6 text-sm text-base-content/55">{matchEventError}</p> : matchEvents.length ? <div className="overflow-x-auto"><table className="w-full min-w-[900px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/55"><th className="px-3 py-3">Recorded</th><th className="px-3 py-3">Event</th><th className="px-3 py-3">Statement line</th><th className="px-3 py-3">Source</th><th className="px-3 py-3">Operator</th><th className="px-3 py-3">Reason</th></tr></thead><tbody>{matchEvents.map(event => <tr key={event.id} className="border-b border-default-100"><td className="px-3 py-3 whitespace-nowrap">{formatTimestamp(event.created_at)}</td><td className="px-3 py-3"><Chip size="sm" color={event.event_type.toLowerCase().includes("unmatch") ? "warning" : "success"} variant="soft">{event.event_type.replaceAll("_", " ").toUpperCase()}</Chip></td><td className="px-3 py-3 font-mono text-xs">{event.statement_line_id}</td><td className="px-3 py-3 text-xs"><span className="capitalize">{event.source_type ?? "—"}</span><div className="font-mono text-[10px] text-base-content/50">{event.payment_id ?? event.refund_id ?? "—"}</div></td><td className="px-3 py-3 font-mono text-xs">{event.actor_user_id ?? "System"}</td><td className="px-3 py-3 text-xs">{event.reason ?? "—"}</td></tr>)}</tbody></table></div> : <p className="py-6 text-sm text-base-content/55">{detailLoading ? "Loading matching activity…" : "No matching activity has been recorded for this batch."}</p>}
                <div className="mt-3 border-t border-default-200 pt-3 text-xs text-base-content/55">Showing {matchEvents.length} of {matchEventTotal} recorded events{matchEventTotal > matchEvents.length ? ". The latest 100 events are shown." : "."}</div>
              </SectionPanel>
            </div>
          </div>}
        </div>
      </main>
    </div>
  );
}

export default function ReconciliationPage() {
  return <OperatorSessionGate><ReconciliationWorkspace /></OperatorSessionGate>;
}
