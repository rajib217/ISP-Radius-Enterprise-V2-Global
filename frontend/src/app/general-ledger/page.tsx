"use client";

/* eslint-disable react-hooks/set-state-in-effect -- Effects synchronize the selected account and cancellable report reads with filter state. */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../components/operator-account-menu";
import { ThemeToggle } from "../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../components/operator-design-system";
import {
  downloadGeneralLedgerCsv, downloadGeneralLedgerPdf, downloadGeneralLedgerXlsx,
  formatMoney, formatTimestamp, getGeneralLedger, getTrialBalance, OperatorApiError,
  type GeneralLedgerReport, type TrialBalanceAccount,
} from "../../lib/operator-api";

function localDate(date: Date): string {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return year + "-" + month + "-" + day;
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function GeneralLedgerWorkspace() {
  const today = useMemo(() => localDate(new Date()), []);
  const monthStart = useMemo(() => today.slice(0, 8) + "01", [today]);
  const [accounts, setAccounts] = useState<TrialBalanceAccount[]>([]);
  const [selectedId, setSelectedId] = useState("");
  const [dateFrom, setDateFrom] = useState(monthStart);
  const [dateTo, setDateTo] = useState(today);
  const [search, setSearch] = useState("");
  const [report, setReport] = useState<GeneralLedgerReport | null>(null);
  const [accountLoading, setAccountLoading] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [accountError, setAccountError] = useState<string | null>(null);
  const [exporting, setExporting] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    void getTrialBalance(today, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setAccounts(result.accounts);
      setSelectedId((current) => current || result.accounts[0]?.account_id || "");
    }).catch((reason: unknown) => {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setAccountError(reason instanceof OperatorApiError ? reason.message : "Chart of accounts could not be loaded.");
    }).finally(() => {
      if (!controller.signal.aborted) setAccountLoading(false);
    });
    return () => controller.abort();
  }, [today]);

  useEffect(() => {
    if (!selectedId || !dateFrom || !dateTo || dateFrom > dateTo) {
      setReport(null);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setReport(null);
    void getGeneralLedger(selectedId, { dateFrom, dateTo, limit: 100, offset: 0 }, controller.signal)
      .then((result) => { if (!controller.signal.aborted) setReport(result); })
      .catch((reason: unknown) => {
        if (reason instanceof DOMException && reason.name === "AbortError") return;
        setError(reason instanceof OperatorApiError ? reason.message : "General ledger could not be loaded.");
      }).finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [selectedId, dateFrom, dateTo]);

  const filteredAccounts = useMemo(() => {
    const query = search.trim().toLowerCase();
    return accounts.filter((account) => !query || [account.code, account.name, account.account_type, account.currency].some((value) => value.toLowerCase().includes(query)));
  }, [accounts, search]);

  const selectedAccount = accounts.find((account) => account.account_id === selectedId) ?? null;

  const exportReport = useCallback(async (format: "PDF" | "CSV" | "XLSX") => {
    if (!selectedId || dateFrom > dateTo) return;
    setExporting(format);
    setError(null);
    try {
      const download = format === "PDF" ? downloadGeneralLedgerPdf : format === "CSV" ? downloadGeneralLedgerCsv : downloadGeneralLedgerXlsx;
      const blob = await download(selectedId, dateFrom, dateTo);
      const extension = format.toLowerCase();
      saveBlob(blob, `general-ledger-${selectedAccount?.code ?? selectedId}-${dateFrom}-to-${dateTo}.${extension}`);
    } catch (reason) {
      setError(reason instanceof OperatorApiError ? reason.message : "The general ledger export could not be generated.");
    } finally {
      setExporting("");
    }
  }, [dateFrom, dateTo, selectedAccount, selectedId]);

  const invalidRange = Boolean(dateFrom && dateTo && dateFrom > dateTo);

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
          <Link href="/refunds" className="sidebar-link">↩ Refund ledger</Link>
          <Link href="/invoices" className="sidebar-link">▤ Invoices</Link>
          <Link href="/reconciliation" className="sidebar-link">⇄ Bank reconciliation</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">ACCOUNTING</span>
          <Link href="/general-ledger" aria-current="page" className="sidebar-link">▥ General ledger</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Read-only posted journal activity with opening, running and closing balances.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / ACCOUNTING / GENERAL LEDGER</div><div className="mt-1 text-sm font-bold">General ledger</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="ACCOUNTING & FINANCIAL CONTROL" title="General ledger" description="Inspect posted and reversed journal activity for an individual chart-of-accounts account, with tenant-local running balances." aside={report ? report.total.toLocaleString() + " journal lines" : "Account-level journal audit"} />
          {accountError && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Chart of accounts unavailable</Alert.Title><Alert.Description>{accountError}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Report filters" description="Choose an account and inclusive tenant-local date range. The report uses the server's accounting calculation.">
            <div className="grid gap-4 lg:grid-cols-[minmax(240px,1.5fr)_1fr_1fr_auto] lg:items-end">
              <div>
                <label htmlFor="ledger-account-search" className="mb-2 block text-xs font-semibold text-base-content/65">Find account</label>
                <input id="ledger-account-search" aria-label="Find chart of accounts" placeholder="Search code, name, type or currency" value={search} onChange={(event) => setSearch(event.target.value)} className="w-full rounded-xl border border-default-300 bg-surface px-3 py-2.5 text-sm" />
                <label htmlFor="ledger-account" className="mb-2 mt-3 block text-xs font-semibold text-base-content/65">Chart of accounts</label>
                <select id="ledger-account" aria-label="Chart of accounts" value={selectedId} onChange={(event) => setSelectedId(event.target.value)} disabled={accountLoading || filteredAccounts.length === 0} className="w-full rounded-xl border border-default-300 bg-surface px-3 py-2.5 text-sm disabled:opacity-60">
                  {filteredAccounts.map((account) => <option key={account.account_id} value={account.account_id}>{account.code} · {account.name} ({account.currency})</option>)}
                </select>
              </div>
              <div><label htmlFor="ledger-date-from" className="mb-2 block text-xs font-semibold text-base-content/65">Date from</label><input id="ledger-date-from" type="date" value={dateFrom} max={dateTo || undefined} onChange={(event) => setDateFrom(event.target.value)} className="w-full rounded-xl border border-default-300 bg-surface px-3 py-2.5 text-sm" /></div>
              <div><label htmlFor="ledger-date-to" className="mb-2 block text-xs font-semibold text-base-content/65">Date to</label><input id="ledger-date-to" type="date" value={dateTo} min={dateFrom || undefined} onChange={(event) => setDateTo(event.target.value)} className="w-full rounded-xl border border-default-300 bg-surface px-3 py-2.5 text-sm" /></div>
              <div className="flex flex-wrap gap-2"><Button size="sm" variant="secondary" onPress={() => { setDateFrom(monthStart); setDateTo(today); }}>This month</Button><Button size="sm" variant="secondary" onPress={() => { setDateFrom(today); setDateTo(today); }}>Today</Button></div>
            </div>
            {invalidRange && <p className="mt-3 text-sm text-danger">The start date must be on or before the end date.</p>}
            {selectedAccount && <p className="mt-4 text-xs text-base-content/55">Selected: {selectedAccount.code} · {selectedAccount.name} · {selectedAccount.account_type} · {selectedAccount.currency}{!selectedAccount.is_active ? " · Inactive account" : ""}</p>}
          </SectionPanel>
          {error && <Alert className="mt-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>General ledger unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <div className="mt-6">
            <SectionPanel title="Account position" description="Opening and closing balances are calculated over the full selected date range, not just the visible page.">
              {loading && <p className="text-sm text-base-content/55">Loading general ledger…</p>}
              {report && <div className="grid gap-3 sm:grid-cols-3">
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Opening balance</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(report.opening_balance, report.account.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Journal lines</div><div className="mt-2 text-xl font-bold tabular-nums">{report.total.toLocaleString()}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Closing balance</div><div className="mt-2 text-xl font-extrabold tabular-nums">{formatMoney(report.closing_balance, report.account.currency)}</div></div>
              </div>}
              {report && <div className="mt-4 flex flex-wrap items-center justify-between gap-3 border-t border-default-200 pt-4">
                <p className="text-xs text-base-content/55">Timezone: {report.timezone}. Journal status basis: posted and reversed entries.</p>
                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="secondary" isDisabled={Boolean(exporting) || report.total > 500} onPress={() => void exportReport("PDF")}>{exporting === "PDF" ? "Preparing PDF…" : "PDF"}</Button>
                  <Button size="sm" variant="secondary" isDisabled={Boolean(exporting) || report.total > 500} onPress={() => void exportReport("CSV")}>{exporting === "CSV" ? "Preparing CSV…" : "CSV"}</Button>
                  <Button size="sm" variant="secondary" isDisabled={Boolean(exporting) || report.total > 500} onPress={() => void exportReport("XLSX")}>{exporting === "XLSX" ? "Preparing Excel…" : "Excel"}</Button>
                </div>
              </div>}
              {report && report.total > 500 && <p className="mt-3 text-xs text-warning">Exports are limited to 500 journal lines. Narrow the date range to export PDF, CSV or Excel.</p>}
            </SectionPanel>
          </div>
          <div className="mt-6">
            <SectionPanel title="Journal activity" description="Chronological journal lines with the server-calculated running normal-side balance.">
              {report?.items.length ? <div className="overflow-x-auto"><table className="w-full min-w-[980px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/55"><th className="px-3 py-3">Effective at</th><th className="px-3 py-3">Journal reference</th><th className="px-3 py-3">Description / memo</th><th className="px-3 py-3">Side</th><th className="px-3 py-3 text-right">Amount</th><th className="px-3 py-3 text-right">Running balance</th></tr></thead><tbody>{report.items.map((item) => <tr key={item.journal_line_id} className="border-b border-default-100 align-top"><td className="whitespace-nowrap px-3 py-3">{formatTimestamp(item.effective_at)}</td><td className="px-3 py-3"><Link href={"/ledger/journals/" + item.journal_entry_id} className="font-mono text-xs text-primary hover:underline">{item.reference}</Link></td><td className="max-w-[320px] px-3 py-3"><div>{item.description}</div>{item.memo && <div className="mt-1 text-xs text-base-content/55">{item.memo}</div>}</td><td className="px-3 py-3"><Chip size="sm" color={item.side === "debit" ? "warning" : "success"} variant="soft">{item.side}</Chip></td><td className="px-3 py-3 text-right font-semibold tabular-nums">{formatMoney(item.amount, report.account.currency)}</td><td className="px-3 py-3 text-right font-semibold tabular-nums">{formatMoney(item.running_balance, report.account.currency)}</td></tr>)}</tbody></table></div> : <p className="py-8 text-center text-sm text-base-content/55">{loading ? "Loading journal activity…" : report ? "No posted journal activity exists for this account and date range." : "Select an account and date range to view journal activity."}</p>}
              {report && <div className="mt-3 border-t border-default-200 pt-3 text-xs text-base-content/55">Showing {report.items.length} of {report.total} journal lines. First 100 lines are shown.</div>}
            </SectionPanel>
          </div>
        </div>
      </main>
    </div>
  );
}

export default function GeneralLedgerPage() {
  return <OperatorSessionGate><GeneralLedgerWorkspace /></OperatorSessionGate>;
}
