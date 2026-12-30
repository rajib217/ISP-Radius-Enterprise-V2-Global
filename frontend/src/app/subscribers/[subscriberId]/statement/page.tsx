"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Alert, Button } from "@heroui/react";
import { OperatorSessionGate } from "../../../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../../../components/operator-account-menu";
import { ThemeToggle } from "../../../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../../../components/operator-design-system";
import {
  downloadSubscriberAccountStatementPdf, formatMoney, formatTimestamp,
  getSubscriberAccountStatement, OperatorApiError, type SubscriberAccountStatement,
} from "../../../../lib/operator-api";

function defaultRange() {
  const now = new Date();
  const end = new Date(now.getFullYear(), now.getMonth() + 1, 0);
  const start = new Date(now.getFullYear(), now.getMonth(), 1);
  const iso = (date: Date) => date.getFullYear() + "-" + String(date.getMonth() + 1).padStart(2, "0") + "-" + String(date.getDate()).padStart(2, "0");
  return { from: iso(start), to: iso(end) };
}

function StatementWorkspace() {
  const { subscriberId } = useParams<{ subscriberId: string }>();
  const [range] = useState(defaultRange);
  const [dateFrom, setDateFrom] = useState(range.from);
  const [dateTo, setDateTo] = useState(range.to);
  const [statement, setStatement] = useState<SubscriberAccountStatement | null>(null);
  const [loading, setLoading] = useState(true);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const [offset, setOffset] = useState(0);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError("");
    try {
      const result = await getSubscriberAccountStatement(subscriberId, { dateFrom, dateTo, limit: 100, offset }, signal);
      setStatement(result);
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "The account statement could not be loaded.");
      setStatement(null);
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [dateFrom, dateTo, offset, subscriberId]);

  useEffect(() => {
    const controller = new AbortController();
    void Promise.resolve().then(() => load(controller.signal));
    return () => controller.abort();
  }, [load]);

  async function exportPdf() {
    setExporting(true);
    setError("");
    try {
      const blob = await downloadSubscriberAccountStatementPdf(subscriberId, dateFrom, dateTo);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = "subscriber-account-statement.pdf";
      anchor.click();
      URL.revokeObjectURL(url);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The PDF could not be downloaded.");
    } finally {
      setExporting(false);
    }
  }

  function applyRange(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setOffset(0);
    void load();
  }

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
        <div className="flex-1"><Link href={`/subscribers/${encodeURIComponent(subscriberId)}`} className="text-xs font-semibold text-primary hover:underline">← Subscriber workspace</Link><div className="mt-1 text-sm font-bold">Account statement</div></div>
        <div className="flex items-center gap-2"><ThemeToggle /><OperatorAccountMenu /></div>
      </header>
      <main className="mx-auto w-full max-w-[1440px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
        <PageHeading eyebrow="BILLING / ACCOUNTS RECEIVABLE" title="Subscriber account statement" description="Historical receivable activity with currency-separated running balances." />
        {error && <Alert className="mb-5" status="danger"><Alert.Indicator /><Alert.Content><Alert.Title>Statement unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
        <SectionPanel title="Statement period" description="Dates are interpreted in the tenant's configured timezone.">
          <form onSubmit={applyRange} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto_auto] sm:items-end">
            <label className="text-xs font-semibold text-base-content/65">From<input type="date" required value={dateFrom} onChange={e => setDateFrom(e.target.value)} className="mt-1 h-10 w-full rounded-xl border border-default-200 bg-surface px-3 text-sm" /></label>
            <label className="text-xs font-semibold text-base-content/65">To<input type="date" required min={dateFrom} value={dateTo} onChange={e => setDateTo(e.target.value)} className="mt-1 h-10 w-full rounded-xl border border-default-200 bg-surface px-3 text-sm" /></label>
            <Button type="submit" isDisabled={loading || dateTo < dateFrom}>Apply period</Button>
            <Button type="button" variant="secondary" isDisabled={!statement || exporting} onPress={() => void exportPdf()}>{exporting ? "Preparing PDF…" : "Export PDF"}</Button>
          </form>
        </SectionPanel>
        {statement && <div className="mt-5">
          <div className="mb-4"><h2 className="text-lg font-bold">{statement.subscriber.full_name}</h2><p className="text-xs text-base-content/55">{statement.subscriber.username} · {statement.date_from} to {statement.date_to} · {statement.timezone}</p></div>
          <div className="mb-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {statement.currency_totals.map(total => <div key={total.currency} className="rounded-2xl border border-default-200 bg-surface p-4"><div className="text-xs font-semibold text-base-content/55">{total.currency} · Closing balance</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(total.closing_balance, total.currency)}</div><div className="mt-2 text-xs text-base-content/55">Opening {formatMoney(total.opening_balance, total.currency)}</div><div className="mt-1 text-xs text-base-content/55">Debits {formatMoney(total.period_debits, total.currency)}</div><div className="mt-1 text-xs text-base-content/55">Credits {formatMoney(total.period_credits, total.currency)}</div></div>)}
          </div>
          <SectionPanel title="Statement transactions" description={`${statement.total.toLocaleString()} recorded events · Each currency is calculated independently.`}>
            {statement.items.length ? <div className="overflow-x-auto"><table className="w-full min-w-[850px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/55"><th className="px-3 py-3">Date</th><th className="px-3 py-3">Type / reference</th><th className="px-3 py-3">Currency</th><th className="px-3 py-3 text-right">Debit</th><th className="px-3 py-3 text-right">Credit</th><th className="px-3 py-3 text-right">Running balance</th></tr></thead><tbody>{statement.items.map((item, index) => <tr key={item.source_type + item.source_id + index} className="border-b border-default-100 last:border-0"><td className="whitespace-nowrap px-3 py-3 text-xs text-base-content/60">{formatTimestamp(item.occurred_at)}</td><td className="px-3 py-3"><div className="font-semibold capitalize">{item.transaction_type.replaceAll("_", " ")}</div><div className="font-mono text-xs text-base-content/55">{item.reference}</div>{item.description && <div className="mt-1 text-xs text-base-content/55">{item.description}</div>}</td><td className="px-3 py-3">{item.currency}</td><td className="px-3 py-3 text-right tabular-nums">{item.debit_amount === "0" ? "—" : formatMoney(item.debit_amount, item.currency)}</td><td className="px-3 py-3 text-right tabular-nums">{item.credit_amount === "0" ? "—" : formatMoney(item.credit_amount, item.currency)}</td><td className="px-3 py-3 text-right font-semibold tabular-nums">{formatMoney(item.running_balance, item.currency)}</td></tr>)}</tbody></table></div> : <p className="py-6 text-sm text-base-content/55">No receivable transactions in this period.</p>}
            <div className="mt-4 flex items-center justify-between border-t border-default-200 pt-4"><span className="text-xs text-base-content/55">Showing {statement.items.length} of {statement.total}</span><div className="flex gap-2"><Button size="sm" variant="secondary" isDisabled={loading || offset === 0} onPress={() => setOffset(v => Math.max(0, v - 100))}>Previous</Button><Button size="sm" variant="secondary" isDisabled={loading || offset + statement.items.length >= statement.total} onPress={() => setOffset(v => v + 100)}>Next</Button></div></div>
          </SectionPanel>
        </div>}
        {loading && !statement && <div className="mt-5 rounded-2xl border border-default-200 p-8 text-sm text-base-content/55">Loading account statement…</div>}
        <p className="mt-5 text-xs text-base-content/50">Read-only accounts-receivable history. Unallocated customer credits and refunds are excluded from invoice receivables. No financial records are changed.</p>
      </main>
    </div>
  );
}

export default function SubscriberStatementPage() {
  return <OperatorSessionGate><StatementWorkspace /></OperatorSessionGate>;
}
