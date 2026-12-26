import Link from "next/link";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../components/operator-session-gate";
import { OperatorAccountMenu } from "../components/operator-account-menu";
import { ThemeToggle } from "../components/operator-theme-toggle";
import { EmptyState, MetricCard, PageHeading, SectionPanel } from "../components/operator-design-system";

const navigation = [
  { label: "Overview", icon: "◫", active: true },
  { label: "Subscribers", icon: "◎", section: "CUSTOMER OPERATIONS", href: "/subscribers" },
  { label: "AAA & Sessions", icon: "⌁", href: "/sessions" },
  { label: "Network", icon: "⌘", section: "NETWORK" },
  { label: "Devices & OLTs", icon: "▦" },
  { label: "Billing & Finance", icon: "▤", section: "BUSINESS" },
  { label: "Payments & Reconciliation", icon: "↗" },
  { label: "Support", icon: "◷" },
  { label: "Analytics", icon: "▥" },
];

const metrics = [
  { label: "Active subscribers", detail: "Subscriber service status", icon: "◎" },
  { label: "Online sessions", detail: "Live RADIUS accounting", icon: "⌁" },
  { label: "Network availability", detail: "BNG, NAS and OLT health", icon: "⌘" },
  { label: "Collections today", detail: "Verified payment totals", icon: "৳" },
];

const readiness = [
  { label: "Application foundation", state: "Ready", kind: "success" },
  { label: "Operator API connection", state: "Pending", kind: "warning" },
  { label: "Authentication & MFA", state: "Pending", kind: "warning" },
  { label: "Live network telemetry", state: "Pending", kind: "warning" },
];

function BrandMark() {
  return (
    <div className="grid size-10 place-items-center rounded-xl bg-primary text-lg font-black text-primary-content shadow-lg shadow-blue-950/25">
      R<span className="sr-only">RADIUS</span>
    </div>
  );
}

export default function OverviewPage() {
  return (
    <OperatorSessionGate>
      <div className="app-shell flex">
        <aside className="desktop-sidebar sidebar-gradient sticky top-0 flex h-screen w-[258px] shrink-0 flex-col px-4 py-5 text-white">
          <div className="mb-9 flex items-center gap-3 px-2">
            <BrandMark />
            <div>
              <div className="text-[14px] font-extrabold tracking-tight text-white">RADIUS Enterprise</div>
              <div className="mt-1 text-[9px] font-bold tracking-[.2em] text-slate-400">GLOBAL OPERATIONS</div>
            </div>
          </div>
          <div className="mb-3 px-3 text-[9px] font-extrabold tracking-[.2em] text-slate-500">WORKSPACE</div>
          <nav aria-label="Primary navigation" className="flex flex-col gap-1">
            {navigation.map((item) => (
              <div key={item.label}>
                {item.section && <div className="mb-2 mt-5 px-3 text-[9px] font-extrabold tracking-[.18em] text-slate-500">{item.section}</div>}
                {item.active ? (
                  <Link className="sidebar-link" href="/" aria-current="page">
                    <span className="sidebar-icon" aria-hidden="true">{item.icon}</span><span>{item.label}</span>
                  </Link>
                ) : item.href ? (
                  <Link className="sidebar-link" href={item.href}>
                    <span className="sidebar-icon" aria-hidden="true">{item.icon}</span><span>{item.label}</span>
                  </Link>
                ) : (
                  <span className="sidebar-link cursor-not-allowed opacity-55" aria-disabled="true">
                    <span className="sidebar-icon" aria-hidden="true">{item.icon}</span>
                    <span className="min-w-0 flex-1">{item.label}</span>
                    <span className="text-[8px] font-bold tracking-wider text-slate-500">SOON</span>
                  </span>
                )}
              </div>
            ))}
          </nav>
          <div className="mt-auto rounded-2xl border border-white/10 bg-white/[.045] p-4">
            <div className="mb-2 flex items-center gap-2 text-[11px] font-bold text-slate-200">
              <span className="size-2 rounded-full bg-amber-400" />Authenticated operator session
            </div>
            <p className="text-[10px] leading-5 text-slate-400">Live subscriber and network telemetry will appear as their authorized dashboard endpoints are integrated.</p>
            <div className="mt-3 border-t border-white/10 pt-3 text-[9px] text-slate-500">Operator Console · v0.1</div>
          </div>
        </aside>

        <main className="min-w-0 flex-1">
          <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
            <div className="flex-1">
              <div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / OVERVIEW</div>
              <div className="mt-1 text-sm font-bold tracking-tight">Operator Console</div>
            </div>
            <div className="flex items-center gap-2 sm:gap-3">
              <Chip className="hidden sm:inline-flex" color="warning" variant="soft" size="sm">SESSION VERIFIED</Chip>
              <ThemeToggle />
              <Button variant="tertiary" size="sm" isDisabled aria-label="Notifications unavailable">♧</Button>
              <OperatorAccountMenu />
            </div>
          </header>

          <nav aria-label="Mobile navigation" className="border-b border-base-300 bg-base-100 px-3 py-2 lg:hidden">
            <ul className="flex flex-nowrap gap-1 overflow-x-auto text-xs">
              <li><span aria-current="page" className="font-bold text-primary">Overview</span></li>
              {navigation.slice(1).map((item) => <li key={item.label}>{item.href ? <Link href={item.href} className="whitespace-nowrap font-semibold text-primary">{item.label}</Link> : <span aria-disabled="true" className="whitespace-nowrap opacity-45">{item.label}</span>}</li>)}
            </ul>
          </nav>

          <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
            <PageHeading eyebrow="NETWORK OPERATIONS" title="Good day, Operator" description="Your command center for subscriber access, network health and business operations." aside="Awaiting authenticated session" />
            <section aria-label="Operational metrics" className="grid gap-4 sm:grid-cols-2 2xl:grid-cols-4">
              {metrics.map((metric) => <MetricCard key={metric.label} {...metric} />)}
            </section>

            <section className="mt-5 grid gap-5 xl:grid-cols-[minmax(0,1.55fr)_minmax(300px,.85fr)]">
              <SectionPanel title="Network & service overview" description="Live topology and service telemetry" status={<Chip color="default" variant="soft" size="sm">NO LIVE FEED</Chip>}>
                <EmptyState icon="⌘" title="Connect your network operations" description="BNG, NAS, OLT and session health will be visualized here when the authenticated monitoring API is available." footer={<Chip color="warning" variant="soft" size="sm">TELEMETRY NOT CONNECTED</Chip>} />
              </SectionPanel>
              <SectionPanel title="Platform readiness" description="Integration milestones">
                <ul className="mt-3 space-y-4">
                  {readiness.map((item) => (
                    <li className="flex items-center justify-between gap-3" key={item.label}>
                      <span className="text-xs font-semibold text-base-content/75">{item.label}</span>
                      <Chip size="sm" color={item.kind === "success" ? "success" : "warning"} variant="soft">{item.state}</Chip>
                    </li>
                  ))}
                </ul>
                <Alert className="mt-4" status="accent"><Alert.Indicator /><Alert.Content><Alert.Title>Data integrity first</Alert.Title><Alert.Description>No subscriber counts, payment totals or network status are simulated.</Alert.Description></Alert.Content></Alert>
              </SectionPanel>
            </section>

            <section className="mt-5 grid gap-5 lg:grid-cols-2">
              <SectionPanel title="Recent activity" description="Audited operator and system events" status={<Chip color="default" variant="soft" size="sm">EMPTY</Chip>}>
                <EmptyState icon="◷" title="No activity feed connected" description="Events will load from the secured audit API." compact />
              </SectionPanel>
              <SectionPanel title="Quick access" description="Core operator workspaces" status={<Chip color="default" variant="soft" size="sm">COMING NEXT</Chip>}>
                <div className="mt-3 grid grid-cols-2 gap-3">
                  {[[ "◎", "Subscribers", "/subscribers" ], [ "⌁", "AAA sessions", "/sessions" ], [ "⌘", "Network", null ], [ "৳", "Billing", null ]].map(([icon, label, href]) => (
                    href ? <Link href={href} className="flex items-center gap-3 rounded-xl border border-base-300 bg-base-200/50 p-3 transition hover:border-primary/40 hover:bg-primary/5" key={label}>
                      <span className="grid size-9 place-items-center rounded-lg bg-base-100 text-sm font-bold text-primary">{icon}</span><span className="text-[11px] font-bold">{label}</span>
                    </Link> : <div className="flex items-center gap-3 rounded-xl border border-base-300 bg-base-200/50 p-3 opacity-65" key={label}>
                      <span className="grid size-9 place-items-center rounded-lg bg-base-100 text-sm font-bold text-primary">{icon}</span><span className="text-[11px] font-bold">{label}</span>
                    </div>
                  ))}
                </div>
              </SectionPanel>
            </section>

            <footer className="mt-8 flex flex-wrap items-center justify-between gap-2 border-t border-base-300/70 pt-5 text-[10px] text-base-content/45">
              <span>ISP RADIUS Enterprise · Secure operator workspace</span>
              <span>Backend-authoritative · No live data connected</span>
            </footer>
          </div>
        </main>
      </div>
    </OperatorSessionGate>
  );
}
