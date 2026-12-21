import { OperatorSessionGate } from "../components/operator-session-gate";

const navigation = [
  { label: "Overview", icon: "◫", active: true },
  { label: "Subscribers", icon: "◎", section: "CUSTOMER OPERATIONS" },
  { label: "AAA & Sessions", icon: "⌁" },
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
    </OperatorSessionGate>
  );
}

export default function OverviewPage() {
  return (
    <OperatorSessionGate>
    <div className="app-shell flex" data-theme="radiuslight">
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
                <a className="sidebar-link" href="/" aria-current="page">
                  <span className="sidebar-icon" aria-hidden="true">{item.icon}</span>
                  <span>{item.label}</span>
                </a>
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
            <span className="size-2 rounded-full bg-amber-400" />
            API connection pending
          </div>
          <p className="text-[10px] leading-5 text-slate-400">Operational data will appear after secure operator authentication is connected.</p>
          <div className="mt-3 border-t border-white/10 pt-3 text-[9px] text-slate-500">Operator Console · v0.1</div>
        </div>
      </aside>

      <main className="min-w-0 flex-1">
        <header className="navbar sticky top-0 z-20 min-h-[72px] border-b border-base-300/70 bg-base-100/95 px-5 backdrop-blur-xl sm:px-8">
          <div className="flex-1">
            <div>
              <div className="text-[11px] font-semibold text-base-content/50">WORKSPACE / OVERVIEW</div>
              <div className="mt-1 text-sm font-bold tracking-tight">Operator Console</div>
            </div>
          </div>
          <div className="flex items-center gap-2 sm:gap-3">
            <div className="badge badge-warning badge-outline hidden gap-1.5 px-3 py-3 text-[10px] font-bold sm:inline-flex">
              <span className="size-1.5 rounded-full bg-warning" /> API NOT CONNECTED
            </div>
            <button className="btn btn-ghost btn-square btn-sm" type="button" aria-label="Notifications unavailable" disabled>
              <span className="text-lg">♧</span>
            </button>
            <div className="avatar placeholder">
              <div className="w-9 rounded-full bg-secondary text-xs font-bold text-secondary-content ring-2 ring-base-200">OP</div>
            </div>
          </div>
        </header>

        <nav aria-label="Mobile navigation" className="border-b border-base-300 bg-base-100 px-3 py-2 lg:hidden">
          <ul className="menu menu-horizontal flex-nowrap gap-1 overflow-x-auto p-0 text-xs">
            <li><a aria-current="page" className="active font-bold">Overview</a></li>
            {navigation.slice(1).map((item) => (
              <li key={item.label}><span aria-disabled="true" className="whitespace-nowrap opacity-45">{item.label}</span></li>
            ))}
          </ul>
        </nav>

        <div className="mx-auto w-full max-w-[1600px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
          <section className="mb-8 flex flex-wrap items-end justify-between gap-5">
            <div>
              <div className="mb-2 flex items-center gap-2 text-[10px] font-extrabold tracking-[.2em] text-primary">
                <span className="h-px w-6 bg-primary" /> NETWORK OPERATIONS
              </div>
              <h1 className="text-3xl font-extrabold tracking-[-.04em] text-base-content sm:text-[2.15rem]">Good day, Operator</h1>
              <p className="mt-2 max-w-2xl text-sm leading-6 text-base-content/60">
                Your command center for subscriber access, network health and business operations.
              </p>
            </div>
            <div className="flex items-center gap-2 rounded-xl border border-base-300 bg-base-100 px-3.5 py-2.5 text-xs text-base-content/60 shadow-sm">
              <span className="text-base">◷</span>
              <span className="font-semibold">Awaiting authenticated session</span>
            </div>
          </section>

          <section aria-label="Operational metrics" className="grid gap-4 sm:grid-cols-2 2xl:grid-cols-4">
            {metrics.map((metric) => (
              <article className="metric-card card border border-base-300/80 bg-base-100 shadow-sm" key={metric.label}>
                <div className="card-body gap-4 p-5">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] font-bold text-base-content/60">{metric.label}</span>
                    <span className="grid size-9 place-items-center rounded-xl bg-primary/10 text-base font-bold text-primary">{metric.icon}</span>
                  </div>
                  <div className="metric-value text-[2rem] font-extrabold text-base-content/35">—</div>
                  <div className="flex items-center gap-2 text-[10px] text-base-content/50">
                    <span className="size-1.5 rounded-full bg-base-300" />
                    {metric.detail}
                  </div>
                </div>
              </article>
            ))}
          </section>

          <section className="mt-5 grid gap-5 xl:grid-cols-[minmax(0,1.55fr)_minmax(300px,.85fr)]">
            <article className="card border border-base-300/80 bg-base-100 shadow-sm">
              <div className="card-body p-5 sm:p-6">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-extrabold">Network & service overview</h2>
                    <p className="mt-1 text-xs text-base-content/55">Live topology and service telemetry</p>
                  </div>
                  <span className="badge badge-ghost text-[9px] font-bold tracking-wider">NO LIVE FEED</span>
                </div>
                <div className="soft-grid mt-3 flex min-h-[250px] flex-col items-center justify-center rounded-2xl border border-dashed border-base-300 px-6 text-center">
                  <div className="mb-4 grid size-14 place-items-center rounded-2xl border border-base-300 bg-base-100 text-2xl text-base-content/35 shadow-sm">⌘</div>
                  <h3 className="text-sm font-bold">Connect your network operations</h3>
                  <p className="mt-2 max-w-sm text-xs leading-5 text-base-content/55">
                    BNG, NAS, OLT and session health will be visualized here when the authenticated monitoring API is available.
                  </p>
                  <span className="mt-4 badge badge-warning badge-outline gap-1.5 text-[9px] font-bold">TELEMETRY NOT CONNECTED</span>
                </div>
              </div>
            </article>

            <article className="card border border-base-300/80 bg-base-100 shadow-sm">
              <div className="card-body p-5 sm:p-6">
                <div>
                  <h2 className="text-sm font-extrabold">Platform readiness</h2>
                  <p className="mt-1 text-xs text-base-content/55">Integration milestones</p>
                </div>
                <ul className="mt-3 space-y-4">
                  {readiness.map((item) => (
                    <li className="flex items-center justify-between gap-3" key={item.label}>
                      <span className="text-xs font-semibold text-base-content/75">{item.label}</span>
                      <span className={item.kind === "success" ? "badge badge-success badge-outline text-[9px] font-bold" : "badge badge-warning badge-outline text-[9px] font-bold"}>
                        {item.state}
                      </span>
                    </li>
                  ))}
                </ul>
                <div className="alert alert-info mt-4 items-start gap-3 rounded-xl py-3 text-left">
                  <span className="text-lg" aria-hidden="true">ⓘ</span>
                  <div>
                    <div className="text-[11px] font-bold">Data integrity first</div>
                    <p className="mt-1 text-[10px] leading-4 opacity-80">No subscriber counts, payment totals or network status are simulated.</p>
                  </div>
                </div>
              </div>
            </article>
          </section>

          <section className="mt-5 grid gap-5 lg:grid-cols-2">
            <article className="card border border-base-300/80 bg-base-100 shadow-sm">
              <div className="card-body p-5 sm:p-6">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-extrabold">Recent activity</h2>
                    <p className="mt-1 text-xs text-base-content/55">Audited operator and system events</p>
                  </div>
                  <span className="badge badge-ghost text-[9px]">EMPTY</span>
                </div>
                <div className="mt-2 rounded-xl border border-dashed border-base-300 px-4 py-8 text-center">
                  <div className="text-2xl text-base-content/25">◷</div>
                  <p className="mt-2 text-xs font-semibold text-base-content/60">No activity feed connected</p>
                  <p className="mt-1 text-[10px] text-base-content/45">Events will load from the secured audit API.</p>
                </div>
              </div>
            </article>
            <article className="card border border-base-300/80 bg-base-100 shadow-sm">
              <div className="card-body p-5 sm:p-6">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-extrabold">Quick access</h2>
                    <p className="mt-1 text-xs text-base-content/55">Core operator workspaces</p>
                  </div>
                  <span className="badge badge-ghost text-[9px]">COMING NEXT</span>
                </div>
                <div className="mt-3 grid grid-cols-2 gap-3">
                  {[
                    ["◎", "Subscribers"],
                    ["⌁", "AAA sessions"],
                    ["⌘", "Network"],
                    ["৳", "Billing"],
                  ].map(([icon, label]) => (
                    <div className="flex items-center gap-3 rounded-xl border border-base-300 bg-base-200/50 p-3 opacity-65" key={label}>
                      <span className="grid size-9 place-items-center rounded-lg bg-base-100 text-sm font-bold text-primary">{icon}</span>
                      <span className="text-[11px] font-bold">{label}</span>
                    </div>
                  ))}
                </div>
              </div>
            </article>
          </section>

          <footer className="mt-8 flex flex-wrap items-center justify-between gap-2 border-t border-base-300/70 pt-5 text-[10px] text-base-content/45">
            <span>ISP RADIUS Enterprise · Secure operator workspace</span>
            <span>Backend-authoritative · No live data connected</span>
          </footer>
        </div>
      </main>
    </div>
  );
}
