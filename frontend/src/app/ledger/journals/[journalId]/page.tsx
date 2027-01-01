"use client";

/* eslint-disable react-hooks/set-state-in-effect -- Effect synchronizes the route journal ID with a cancellable detail read. */

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Alert, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../../../components/operator-account-menu";
import { ThemeToggle } from "../../../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../../../components/operator-design-system";
import { formatMoney, formatTimestamp, getJournalEntry, OperatorApiError, type JournalEntryDetail } from "../../../../lib/operator-api";

function JournalDetailWorkspace() {
  const params = useParams<{ journalId: string }>();
  const journalId = params.journalId;
  const [journal, setJournal] = useState<JournalEntryDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setJournal(null);
    void getJournalEntry(journalId, controller.signal).then((result) => {
      if (!controller.signal.aborted) setJournal(result);
    }).catch((reason: unknown) => {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "Journal detail could not be loaded.");
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [journalId]);

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
        <div className="flex-1"><Link href="/general-ledger" className="text-xs font-semibold text-primary hover:underline">← General ledger</Link><div className="mt-1 text-sm font-bold">Journal entry detail</div></div>
        <div className="flex items-center gap-2 sm:gap-3"><Chip size="sm" variant="soft">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
      </header>
      <main className="mx-auto w-full max-w-[1180px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
        {loading && <div className="rounded-2xl border border-default-200 p-8 text-sm text-base-content/60">Loading journal entry…</div>}
        {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Journal unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
        {journal && <>
          <PageHeading eyebrow="ACCOUNTING / POSTED JOURNAL" title={journal.reference} description={journal.description} aside={formatTimestamp(journal.effective_at)} />
          <div className="mb-5 flex flex-wrap items-center gap-2"><Chip size="sm" color={journal.status === "posted" ? "success" : "warning"} variant="soft">{journal.status.toUpperCase()}</Chip><Chip size="sm" color={journal.is_balanced ? "success" : "danger"} variant="soft">{journal.is_balanced ? "BALANCED" : "OUT OF BALANCE"}</Chip><span className="text-xs text-base-content/55">Journal ID: <span className="font-mono">{journal.journal_id}</span></span></div>
          {journal.reversal_of && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Reversal entry</Alert.Title><Alert.Description>This journal reverses the original entry {journal.reversal_of}.</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Journal totals" description="Posted double-entry totals from the immutable journal record.">
            <div className="grid gap-3 sm:grid-cols-2"><div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Total debits</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(journal.debit_total, journal.lines[0]?.currency ?? "")}</div></div><div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Total credits</div><div className="mt-2 text-xl font-bold tabular-nums">{formatMoney(journal.credit_total, journal.lines[0]?.currency ?? "")}</div></div></div>
            <div className="mt-4 text-xs text-base-content/55">Created {formatTimestamp(journal.created_at)}. Each journal line retains its own account and currency.</div>
          </SectionPanel>
          <div className="mt-5"><SectionPanel title="Journal lines" description="Debit and credit lines are displayed exactly as recorded. No values are recalculated in the browser.">
            <div className="overflow-x-auto"><table className="w-full min-w-[780px] text-left text-sm"><thead><tr className="border-b border-default-200 text-xs text-base-content/55"><th className="px-3 py-3">Line</th><th className="px-3 py-3">Account</th><th className="px-3 py-3">Memo</th><th className="px-3 py-3">Side</th><th className="px-3 py-3 text-right">Amount</th></tr></thead><tbody>{journal.lines.map((line) => <tr key={line.line_id} className="border-b border-default-100"><td className="px-3 py-3 text-xs text-base-content/55">{line.line_number}</td><td className="px-3 py-3"><div className="font-semibold">{line.account_code} · {line.account_name}</div><div className="mt-1 text-xs text-base-content/50">{line.account_type} · {line.currency}</div></td><td className="px-3 py-3">{line.memo ?? "—"}</td><td className="px-3 py-3"><Chip size="sm" color={line.side === "debit" ? "warning" : "success"} variant="soft">{line.side}</Chip></td><td className="px-3 py-3 text-right font-semibold tabular-nums">{formatMoney(line.amount, line.currency)}</td></tr>)}</tbody></table></div>
          </SectionPanel></div>
        </>}
      </main>
    </div>
  );
}

export default function JournalDetailPage() {
  return <OperatorSessionGate><JournalDetailWorkspace /></OperatorSessionGate>;
}
