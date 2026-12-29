"use client";

import { useCallback, useEffect, useState, type FormEvent } from "react";
import Link from "next/link";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../components/operator-account-menu";
import { ThemeToggle } from "../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../components/operator-design-system";
import { OperatorDataTable, type OperatorColumn } from "../../components/operator-data-table";
import {
  formatMoney, formatSpeed, formatTimestamp, getSubscriberDirectory,
  OperatorApiError, type SubscriberDirectoryItem, type SubscriberStatus,
} from "../../lib/operator-api";

const PAGE_SIZE = 50;
const columns: OperatorColumn<SubscriberDirectoryItem>[] = [
  { id: "identity", header: "Subscriber", cell: (row) => <div><Link href={"/subscribers/" + encodeURIComponent(row.id)} className="font-semibold text-foreground hover:text-primary hover:underline">{row.full_name}</Link><div className="mt-0.5 font-mono text-[11px] text-base-content/55">{row.username}</div></div>, sortValue: (row) => row.username },
  { id: "status", header: "Service status", cell: (row) => <Chip size="sm" variant="soft" color={row.status === "active" ? "success" : row.status === "suspended" ? "warning" : "default"}>{row.status.toUpperCase()}</Chip>, sortValue: (row) => row.status },
  { id: "plan", header: "Service plan", cell: (row) => <div><div className="font-semibold">{row.plan_name}</div><div className="mt-0.5 text-[11px] text-base-content/55">{row.plan_code}</div></div>, sortValue: (row) => row.plan_name },
  { id: "speed", header: "Download / Upload", cell: (row) => <span className="text-xs tabular-nums">{formatSpeed(row.download_bps)} / {formatSpeed(row.upload_bps)}</span>, sortValue: (row) => row.download_bps },
  { id: "price", header: "Plan price", align: "end", cell: (row) => <span className="font-semibold tabular-nums">{formatMoney(row.plan_price, row.currency)}</span>, sortValue: (row) => Number(row.plan_price) },
  { id: "created", header: "Created", cell: (row) => formatTimestamp(row.created_at), sortValue: (row) => row.created_at },
];

function SubscribersWorkspace() {
  const [rows, setRows] = useState<SubscriberDirectoryItem[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [status, setStatus] = useState<SubscriberStatus | "all">("all");
  const [searchDraft, setSearchDraft] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const result = await getSubscriberDirectory({ status, search, limit: PAGE_SIZE, offset }, signal);
      setRows(result.items);
      setTotal(result.total);
      setHasMore(result.has_more);
      setUpdatedAt(new Date().toISOString());
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "The subscriber directory could not be loaded.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [offset, search, status]);

  useEffect(() => {
    const controller = new AbortController();
    const task = window.setTimeout(() => { void load(controller.signal); }, 0);
    return () => { window.clearTimeout(task); controller.abort(); };
  }, [load]);

  function applySearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setOffset(0);
    setSearch(searchDraft.trim());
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
          <Link href="/subscribers" aria-current="page" className="sidebar-link"><span className="sidebar-icon" aria-hidden="true">◎</span>Subscribers</Link>
          <Link href="/sessions" className="sidebar-link"><span className="sidebar-icon" aria-hidden="true">⌁</span>AAA &amp; Sessions</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">NETWORK</span>
          <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true"><span className="sidebar-icon" aria-hidden="true">⌘</span>Network</span>
          <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true"><span className="sidebar-icon" aria-hidden="true">▦</span>Devices &amp; OLTs</span>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">BUSINESS</span>
          <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true"><span className="sidebar-icon" aria-hidden="true">▤</span>Billing &amp; Finance</span>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">Read-only directory. Subscriber changes and credential operations are not exposed here.</div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / SUBSCRIBERS</div><div className="mt-1 text-sm font-bold">Subscriber directory</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="CUSTOMER OPERATIONS" title="Subscribers" description="Tenant-scoped subscriber identities, service status and assigned service plans." aside={updatedAt ? "Updated " + formatTimestamp(updatedAt) : "Awaiting directory data"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Subscriber directory unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Subscriber directory" description="Search by username or full-name prefix. Filters and pagination are enforced by the backend." status={<Chip size="sm" variant="soft" color="default">{loading ? "LOADING" : total.toLocaleString() + " RECORDS"}</Chip>}>
            <form onSubmit={applySearch} className="my-4 grid gap-3 sm:grid-cols-[minmax(0,1fr)_190px_auto]">
              <label className="text-xs font-semibold text-base-content/65">Search subscribers<input value={searchDraft} onChange={(event) => setSearchDraft(event.target.value)} maxLength={128} placeholder="Username or full name prefix" className="mt-1 h-10 w-full rounded-xl border border-default-200 bg-surface px-3 text-sm text-foreground outline-none focus:border-primary focus:ring-2 focus:ring-primary/15" /></label>
              <label className="text-xs font-semibold text-base-content/65">Service status<select value={status} onChange={(event) => { setStatus(event.target.value as SubscriberStatus | "all"); setOffset(0); }} className="mt-1 h-10 w-full rounded-xl border border-default-200 bg-surface px-3 text-sm text-foreground"><option value="all">All statuses</option><option value="active">Active</option><option value="pending">Pending</option><option value="suspended">Suspended</option><option value="terminated">Terminated</option></select></label>
              <div className="flex items-end gap-2">
                <Button type="submit" className="w-full sm:w-auto">Search</Button>
                <Button type="button" variant="secondary" isDisabled={loading} onPress={() => void load()} className="w-full sm:w-auto">
                  {loading ? "Refreshing…" : "Refresh"}
                </Button>
              </div>
            </form>
            <OperatorDataTable rows={rows} columns={columns} getRowId={(row) => row.id} getSearchText={(row) => row.username + " " + row.full_name + " " + row.plan_name + " " + row.plan_code} initialPageSize={PAGE_SIZE} pageSizeOptions={[PAGE_SIZE]} loading={loading} error={error} emptyTitle="No subscribers found" emptyDescription="No subscriber records match these filters for the current tenant." />
            <div className="mt-4 flex items-center justify-between border-t border-base-300 pt-4">
              <span className="text-xs text-base-content/55">Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + rows.length, total)} of {total.toLocaleString()}</span>
              <div className="flex gap-2"><Button size="sm" variant="secondary" isDisabled={loading || offset === 0} onPress={() => setOffset((value) => Math.max(0, value - PAGE_SIZE))}>Previous</Button><Button size="sm" variant="secondary" isDisabled={loading || !hasMore} onPress={() => setOffset((value) => value + PAGE_SIZE)}>Next</Button></div>
            </div>
          </SectionPanel>
          <p className="mt-4 text-xs leading-5 text-base-content/50">Only basic subscriber and plan metadata is returned. Contact details, password hashes, credentials and session state are excluded.</p>
        </div>
      </main>
    </div>
  );
}

export default function SubscribersPage() {
  return <OperatorSessionGate><SubscribersWorkspace /></OperatorSessionGate>;
}
