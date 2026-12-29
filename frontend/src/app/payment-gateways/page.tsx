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
  formatTimestamp, getPaymentGatewayAccounts, OperatorApiError,
  type PaymentGatewayAccount,
} from "../../lib/operator-api";

const columns: OperatorColumn<PaymentGatewayAccount>[] = [
  {
    id: "provider",
    header: "Provider",
    cell: (row) => <div className="font-semibold capitalize">{row.provider.replaceAll("_", " ")}</div>,
    sortValue: (row) => row.provider,
  },
  {
    id: "account",
    header: "Merchant account alias",
    cell: (row) => <span className="font-mono text-xs">{row.account_key}</span>,
    sortValue: (row) => row.account_key,
  },
  {
    id: "status",
    header: "Account status",
    cell: (row) => {
      const known = row.status === "active" || row.status === "disabled";
      return <Chip size="sm" variant="soft" color={row.status === "active" ? "success" : "default"}>{known ? row.status.toUpperCase() : "UNKNOWN: " + row.status}</Chip>;
    },
    sortValue: (row) => row.status,
  },
  {
    id: "credential",
    header: "Credential version",
    cell: (row) => <span className="tabular-nums">{row.credential_version == null ? "Not configured" : "v" + row.credential_version}</span>,
    sortValue: (row) => row.credential_version ?? 0,
  },
  {
    id: "updated",
    header: "Last updated",
    cell: (row) => formatTimestamp(row.updated_at),
    sortValue: (row) => row.updated_at,
  },
];

function PaymentGatewayAccountsWorkspace() {
  const [rows, setRows] = useState<PaymentGatewayAccount[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [updatedAt, setUpdatedAt] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const result = await getPaymentGatewayAccounts({ limit: 100, offset: 0 }, signal);
      setRows(result.items);
      setUpdatedAt(new Date().toISOString());
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError
        ? reason.message
        : "The payment gateway account inventory could not be loaded.");
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const task = window.setTimeout(() => { void load(controller.signal); }, 0);
    return () => { window.clearTimeout(task); controller.abort(); };
  }, [load]);

  function refresh() {
    setRefreshing(true);
    void load();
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
          <Link href="/subscribers" className="sidebar-link"><span className="sidebar-icon" aria-hidden="true">◎</span>Subscribers</Link>
          <Link href="/sessions" className="sidebar-link"><span className="sidebar-icon" aria-hidden="true">⌁</span>AAA &amp; Sessions</Link>
          <span className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">BUSINESS</span>
          <Link href="/payment-gateways" aria-current="page" className="sidebar-link"><span className="sidebar-icon" aria-hidden="true">↗</span>Payment gateways</Link>
        </nav>
        <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4 text-[10px] leading-5 text-slate-400">
          Read-only gateway inventory. Secret values are never returned by this view. Credential mutations will be added in a separately reviewed workflow.
        </div>
      </aside>
      <main className="min-w-0 flex-1">
        <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1"><div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / BILLING / GATEWAYS</div><div className="mt-1 text-sm font-bold">Payment gateway accounts</div></div>
          <div className="flex items-center gap-2 sm:gap-3"><Chip color="success" variant="soft" size="sm" className="hidden sm:inline-flex">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
        </header>
        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <PageHeading eyebrow="BILLING & FINANCE" title="Payment gateways" description="Tenant-scoped merchant account inventory and credential metadata. Secret credentials are never displayed." aside={updatedAt ? "Updated " + formatTimestamp(updatedAt) : "Awaiting gateway data"} />
          {error && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Gateway inventory unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
          <SectionPanel title="Configured gateway accounts" description="Metadata only. Provider readiness and live processing are not inferred from credential presence." status={<div className="flex items-center gap-2"><Chip size="sm" variant="soft" color="default">{loading ? "LOADING" : rows.length + " SHOWN"}</Chip><Button size="sm" variant="secondary" isDisabled={refreshing || loading} onPress={refresh}>Refresh</Button></div>}>
            <OperatorDataTable
              rows={rows}
              columns={columns}
              getRowId={(row) => row.provider + ":" + row.account_key}
              getSearchText={(row) => [row.provider, row.account_key, row.status].join(" ")}
              searchPlaceholder="Search provider or account alias"
              loading={loading}
              emptyTitle="No gateway accounts configured"
              emptyDescription="No merchant account metadata is available for this tenant. Credential management actions are not exposed in this read-only slice."
              initialPageSize={10}
            />
            <p className="mt-4 text-[11px] leading-5 text-base-content/50">Showing at most 100 accounts from the backend. Account status does not certify provider onboarding, sandbox validation or live payment readiness.</p>
          </SectionPanel>
        </div>
      </main>
    </div>
  );
}

export default function PaymentGatewayAccountsPage() {
  return <OperatorSessionGate><PaymentGatewayAccountsWorkspace /></OperatorSessionGate>;
}
