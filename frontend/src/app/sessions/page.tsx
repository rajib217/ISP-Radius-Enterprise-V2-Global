"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Alert, Button, Card, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../components/operator-account-menu";
import { ThemeToggle } from "../../components/operator-theme-toggle";
import { MetricCard, PageHeading, SectionPanel } from "../../components/operator-design-system";
import { OperatorDataTable, type OperatorColumn } from "../../components/operator-data-table";
import {
  formatBytes,
  formatDuration,
  formatTimestamp,
  getSessionPage,
  getSessionSummary,
  OperatorApiError,
  type OperatorSessionState,
  type SessionSummary,
  type SubscriberSession,
} from "../../lib/operator-api";

const PAGE_SIZE = 50;

const emptySummary: SessionSummary = {
  total_sessions: 0, online: 0, stale: 0, offline: 0, input_octets: 0, output_octets: 0,
};

const columns: OperatorColumn<SubscriberSession>[] = [
  {
    id: "username", header: "Subscriber", mobileLabel: "Subscriber",
    cell: (row) => <span className="font-semibold text-foreground">{row.username}</span>,
    sortValue: (row) => row.username,
  },
  {
    id: "state", header: "Session state",
    cell: (row) => <Chip size="sm" variant="soft" color={row.state === "online" ? "success" : row.state === "stale" ? "warning" : "default"}>{row.state.toUpperCase()}</Chip>,
    sortValue: (row) => row.state,
  },
  {
    id: "nas", header: "NAS / BNG",
    cell: (row) => <span className="font-mono text-xs">{row.nas_identifier}</span>,
    sortValue: (row) => row.nas_identifier,
  },
  {
    id: "duration", header: "Duration", align: "end",
    cell: (row) => formatDuration(row.duration_seconds),
    sortValue: (row) => row.duration_seconds,
  },
  {
    id: "download", header: "Downloaded", align: "end",
    cell: (row) => formatBytes(row.input_octets ?? 0),
    sortValue: (row) => row.input_octets ?? 0,
  },
  {
    id: "upload", header: "Uploaded", align: "end",
    cell: (row) => formatBytes(row.output_octets ?? 0),
    sortValue: (row) => row.output_octets ?? 0,
  },
  {
    id: "lastUpdate", header: "Last accounting update",
    cell: (row) => formatTimestamp(row.last_event_at),
    sortValue: (row) => row.last_event_at,
  },
];

function SessionsWorkspace() {
  const [summary, setSummary] = useState<SessionSummary>(emptySummary);
  const [rows, setRows] = useState<SubscriberSession[]>([]);
  const [stateFilter, setStateFilter] = useState<OperatorSessionState | "all">("all");
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [nasIdentifier, setNasIdentifier] = useState("");
  const [offset, setOffset] = useState(0);
  const [hasNext, setHasNext] = useState(false);
  const [loading, setLoading] = useState(true);
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [tableError, setTableError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(null);

  const refresh = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setTableError(null);
    setSummaryError(null);
    try {
      const [page, totals] = await Promise.all([
        getSessionPage({ state: stateFilter, search, nasIdentifier, limit: PAGE_SIZE, offset }, signal),
        getSessionSummary(signal),
      ]);
      setRows(page.items);
      setHasNext(page.items.length === PAGE_SIZE);
      setSummary(totals);
      setLastUpdated(new Date().toISOString());
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      const message = error instanceof OperatorApiError
        ? error.message
        : "The session information could not be loaded.";
      setTableError(message);
      setSummaryError(message);
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [nasIdentifier, offset, search, stateFilter]);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);

  function applyFilters(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setOffset(0);
    setSearch(searchInput.trim());
  }

  function changeState(value: OperatorSessionState | "all") {
    setStateFilter(value);
    setOffset(0);
  }

  return (
    <div className="app-shell flex">
      <aside className="desktop-sidebar sidebar-gradient sticky top-0 flex h-screen w-[258px] shrink-0 flex-col px-4 py-5 text-white">
        <Link href="/" className="mb-9 flex items-center gap-3 px-2">
          <span className="grid size-10 place-items-center rounded-xl bg-primary text-lg font-black text-primary-content">R</span>
          <span><span className="block text-[14px] font-extrabold tracking-tight">RADIUS Enterprise</span><span className="mt-1 block text-[9px] font-bold tracking-[.2em] text-slate-400">GLOBAL OPERATIONS</span></span>
        </Link>
        <div className="mb-3 px-3 text-[9px] font-extrabold tracking-[.2em] text-slate-500">WORKSPACE</div>
        <nav aria-label="Primary navigation" className="flex flex-col gap-1">
          <Link href="/" className="sidebar-link"><span className="sidebar-icon" aria-hidden="true">◫</span>Overview</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">CUSTOMER OPERATIONS</span>
          <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true"><span className="sidebar-icon" aria-hidden="true">◎</span>Subscribers <span className="ml-auto text-[8px] text-slate-500">API PENDING</span></span>
          <Link href="/sessions" aria-current="page" className="sidebar-link"><span className="sidebar-icon" aria-hidden="true">⌁</span>AAA &amp; Sessions</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">NETWORK</span>
          <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true"><span className="sidebar-icon" aria-hidden="true">⌘</span>Network</span>
          <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true"><span className="sidebar-icon" aria-hidden="true">▦</span>Devices &amp; OLTs</span>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">BUSINESS</span>
          <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true"><span className="sidebar-icon" aria-hidden="true">▤</span>Billing &amp; Finance</span>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Read-only session monitoring. Stale accounting is not proof of disconnection.</div>
      </aside>

      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / AAA &amp; SESSIONS</div><div className="mt-1 text-sm font-bold">Live subscriber sessions</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>

        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="AAA & NETWORK ACCESS" title="Subscriber sessions" description="Tenant-scoped RADIUS accounting sessions with online, stale and offline classification." aside={lastUpdated ? `Updated ${formatTimestamp(lastUpdated)}` : "Awaiting session data"} />
          {summaryError && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Session API unavailable</Alert.Title><Alert.Description>{summaryError}</Alert.Description></Alert.Content></Alert>}
          <section aria-label="Session summary" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <MetricCard label="Total sessions" detail="Current tenant session records" icon="⌁" />
            <MetricCard label="Online" detail="Recent accounting updates" icon="●" />
            <MetricCard label="Stale" detail="Accounting updates overdue" icon="◷" />
            <MetricCard label="Offline" detail="Stopped session records" icon="○" />
          </section>
          <section className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Live session counts">
            {[
              { label: "Total sessions", value: summary.total_sessions },
              { label: "Online", value: summary.online },
              { label: "Stale", value: summary.stale },
              { label: "Offline", value: summary.offline },
            ].map((item) => <Card key={item.label} className="border border-default-200 bg-surface shadow-sm"><Card.Content className="p-4"><div className="text-xs font-semibold text-base-content/55">{item.label}</div><div className="mt-2 text-2xl font-extrabold tabular-nums">{summaryError ? "—" : item.value.toLocaleString()}</div></Card.Content></Card>)}
          </section>

          <SectionPanel title="Session inventory" description="Search by subscriber username or session ID. Filters are applied by the backend within your authenticated tenant." status={<Chip size="sm" color="default" variant="soft">MAX 50 / PAGE</Chip>}>
            <form onSubmit={applyFilters} className="my-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_180px_minmax(0,1fr)_auto]">
              <label className="text-xs font-semibold text-base-content/65">Search username / session ID<input value={searchInput} onChange={(event) => setSearchInput(event.target.value)} maxLength={128} placeholder="Search subscriber or session" className="mt-1 h-10 w-full rounded-xl border border-default-200 bg-surface px-3 text-sm text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/15" /></label>
              <label className="text-xs font-semibold text-base-content/65">Session state<select value={stateFilter} onChange={(event) => changeState(event.target.value as OperatorSessionState | "all")} className="mt-1 h-10 w-full rounded-xl border border-default-200 bg-surface px-3 text-sm text-foreground"><option value="all">All states</option><option value="online">Online</option><option value="stale">Stale</option><option value="offline">Offline</option></select></label>
              <label className="text-xs font-semibold text-base-content/65">NAS / BNG identifier<input value={nasIdentifier} onChange={(event) => { setNasIdentifier(event.target.value); setOffset(0); }} maxLength={253} placeholder="Exact NAS identifier" className="mt-1 h-10 w-full rounded-xl border border-default-200 bg-surface px-3 text-sm text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/15" /></label>
              <div className="flex items-end"><Button type="submit" className="w-full sm:w-auto">Apply filters</Button></div>
            </form>
            <OperatorDataTable rows={rows} columns={columns} getRowId={(row) => row.id} getSearchText={(row) => `${row.username} ${row.session_id} ${row.nas_identifier}`} initialPageSize={PAGE_SIZE} pageSizeOptions={[PAGE_SIZE]} loading={loading} error={tableError} emptyTitle="No matching sessions" emptyDescription="No session records match these filters for the current tenant." />
            <div className="mt-4 flex items-center justify-between border-t border-base-300 pt-4">
              <span className="text-xs text-base-content/55">Offset {offset.toLocaleString()} · {rows.length} records returned</span>
              <div className="flex gap-2"><Button size="sm" variant="secondary" isDisabled={loading || offset === 0} onPress={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}>Previous</Button><Button size="sm" variant="secondary" isDisabled={loading || !hasNext} onPress={() => setOffset((value) => value + PAGE_SIZE)}>Next</Button></div>
            </div>
          </SectionPanel>
          <p className="mt-4 text-xs leading-5 text-base-content/50">Traffic totals reflect cumulative RADIUS accounting counters. “Stale” means the last accounting update is older than the monitoring threshold, not that the subscriber is confirmed disconnected. This screen is read-only.</p>
        </div>
      </main>
    </div>
  );
}

export default function SessionsPage() {
  return <OperatorSessionGate><SessionsWorkspace /></OperatorSessionGate>;
}
