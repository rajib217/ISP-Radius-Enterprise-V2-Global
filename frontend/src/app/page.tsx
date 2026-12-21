const navigation = [
  { label: "Overview", icon: "◫", active: true },
  { label: "Subscribers", icon: "◎" },
  { label: "AAA & Sessions", icon: "⌁" },
  { label: "Network", icon: "⌘" },
  { label: "Billing & Finance", icon: "▤" },
  { label: "Support", icon: "◷" },
  { label: "Analytics", icon: "▥" },
];

const metrics = [
  { label: "Active subscribers", value: "—", note: "Awaiting live API connection" },
  { label: "Online sessions", value: "—", note: "Awaiting live API connection" },
  { label: "Network availability", value: "—", note: "Awaiting telemetry contract" },
  { label: "Collection today", value: "—", note: "Awaiting billing API connection" },
];

export default function OverviewPage() {
  return (
    <div className="shell">
      <aside className="sidebar" aria-label="Primary navigation">
        <div className="mb-10 flex items-center gap-3 px-2">
          <div className="brand-mark" aria-hidden="true">R</div>
          <div className="brand-name">
            <div className="text-sm font-bold tracking-tight text-white">RADIUS Enterprise</div>
            <div className="mt-0.5 text-[10px] text-slate-400">GLOBAL OPERATOR</div>
          </div>
        </div>
        <div className="sidebar-caption mb-3 px-3 text-[10px] font-bold tracking-[.12em] text-slate-500">WORKSPACE</div>
        <nav className="space-y-1">
          {navigation.map((item) => (
            item.active ? (
              <a className="nav-link" href="/" aria-current="page" key={item.label}>
                <span className="w-5 text-center text-base" aria-hidden="true">{item.icon}</span>
                <span className="nav-label">{item.label}</span>
              </a>
            ) : (
              <span className="nav-link cursor-not-allowed opacity-60" aria-disabled="true" key={item.label}>
                <span className="w-5 text-center text-base" aria-hidden="true">{item.icon}</span>
                <span className="nav-label">{item.label}</span>
                <span className="ml-auto hidden text-[9px] text-slate-500 sm:inline">SOON</span>
              </span>
            )
          ))}
        </nav>
        <div className="mt-10 border-t border-slate-700/70 pt-5">
          <div className="sidebar-caption px-3 text-[10px] font-bold tracking-[.12em] text-slate-500">ADMINISTRATION</div>
          <span className="nav-link mt-2 cursor-not-allowed opacity-60" aria-disabled="true">
            <span className="w-5 text-center" aria-hidden="true">⚙</span>
            <span className="nav-label">Settings</span>
          </span>
        </div>
        <div className="mt-auto hidden pt-16 text-[11px] leading-5 text-slate-500 md:block">
          <div className="border-t border-slate-700/70 pt-4">Secure operator workspace</div>
          <div>Frontend foundation · v0.1</div>
        </div>
      </aside>

      <main className="main-area">
        <header className="topbar">
          <div>
            <div className="text-sm font-semibold">Operator workspace</div>
            <div className="mt-0.5 text-xs muted">Overview</div>
          </div>
          <div className="flex items-center gap-3">
            <span className="hidden rounded-full border border-amber-200 bg-amber-50 px-3 py-1.5 text-[11px] font-semibold text-amber-800 sm:inline-flex">
              API not connected
            </span>
            <div className="grid h-9 w-9 place-items-center rounded-full bg-slate-100 text-xs font-bold text-slate-600" aria-label="Operator profile placeholder">OP</div>
          </div>
        </header>

        <div className="content">
          <div className="mb-7 flex flex-wrap items-end justify-between gap-4">
            <div>
              <div className="eyebrow mb-2">NETWORK OPERATIONS</div>
              <h1 className="text-2xl font-bold tracking-tight sm:text-[28px]">Overview</h1>
              <p className="mt-2 max-w-2xl text-sm leading-6 muted">
                A single workspace for subscriber access, network health and billing operations.
              </p>
            </div>
            <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-600">
              Data source: not connected
            </div>
          </div>

          <section aria-labelledby="metrics-heading">
            <div id="metrics-heading" className="sr-only">Key operational metrics</div>
            <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
              {metrics.map((metric) => (
                <article className="panel p-5" key={metric.label}>
                  <div className="text-xs font-semibold muted">{metric.label}</div>
                  <div className="mt-4 text-3xl font-bold tracking-tight text-slate-400" aria-label={metric.label + ": unavailable"}>{metric.value}</div>
                  <div className="mt-2 text-[11px] muted">{metric.note}</div>
                </article>
              ))}
            </div>
          </section>

          <section className="mt-5 grid gap-5 xl:grid-cols-[1.5fr_1fr]">
            <article className="panel p-5 sm:p-6">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-sm font-bold">Operations activity</h2>
                  <p className="mt-1 text-xs muted">Recent platform events will appear here.</p>
                </div>
                <span className="rounded-md bg-slate-100 px-2.5 py-1 text-[10px] font-semibold text-slate-600">LIVE DATA PENDING</span>
              </div>
              <div className="mt-6 flex min-h-52 flex-col items-center justify-center rounded-lg border border-dashed border-slate-200 bg-slate-50/70 px-5 text-center">
                <div className="mb-3 grid h-10 w-10 place-items-center rounded-xl bg-white text-lg text-slate-400 shadow-sm" aria-hidden="true">⌁</div>
                <div className="text-sm font-semibold text-slate-700">No operational feed connected</div>
                <p className="mt-1 max-w-sm text-xs leading-5 muted">This panel will use the authenticated monitoring API once the frontend API contract is wired in.</p>
              </div>
            </article>

            <article className="panel p-5 sm:p-6">
              <h2 className="text-sm font-bold">System readiness</h2>
              <p className="mt-1 text-xs muted">Frontend foundation status</p>
              <ul className="mt-5 space-y-4">
                {[
                  ["Application shell", "Ready", "complete"],
                  ["Design tokens", "Ready", "complete"],
                  ["Operator API", "Not connected", "pending"],
                  ["Authentication flow", "Not connected", "pending"],
                ].map(([label, status, state]) => (
                  <li className="flex items-center justify-between gap-3 border-b border-slate-100 pb-3 last:border-0 last:pb-0" key={label}>
                    <span className="text-xs font-medium text-slate-700">{label}</span>
                    <span className={state === "complete" ? "text-[11px] font-semibold text-emerald-700" : "text-[11px] font-semibold text-amber-700"}>
                      {state === "complete" ? "✓ " : "○ "}{status}
                    </span>
                  </li>
                ))}
              </ul>
              <p className="mt-5 rounded-lg bg-blue-50 px-3 py-2.5 text-[11px] leading-5 text-blue-800">
                No subscriber, payment or network data is fabricated in this preview.
              </p>
            </article>
          </section>
          <footer className="mt-8 flex flex-wrap justify-between gap-2 text-[11px] muted">
            <span>ISP RADIUS Enterprise · Operator Console</span>
            <span>Secure by backend contract · API integration pending</span>
          </footer>
        </div>
      </main>
    </div>
  );
}
