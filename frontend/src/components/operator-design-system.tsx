import type { ReactNode } from "react";
import { Card } from "@heroui/react";

type PageHeadingProps = {
  eyebrow: string;
  title: string;
  description: string;
  aside?: string;
};

export function PageHeading({ eyebrow, title, description, aside }: PageHeadingProps) {
  return (
    <section className="mb-8 flex flex-wrap items-end justify-between gap-5">
      <div>
        <div className="mb-2 flex items-center gap-2 text-[10px] font-extrabold tracking-[.2em] text-primary">
          <span className="h-px w-6 bg-primary" />{eyebrow}
        </div>
        <h1 className="text-3xl font-extrabold tracking-[-.04em] text-base-content sm:text-[2.15rem]">{title}</h1>
        <p className="mt-2 max-w-2xl text-sm leading-6 text-base-content/60">{description}</p>
      </div>
      {aside && (
        <div className="flex items-center gap-2 rounded-xl border border-base-300 bg-base-100 px-3.5 py-2.5 text-xs text-base-content/60 shadow-sm">
          <span className="text-base" aria-hidden="true">◷</span><span className="font-semibold">{aside}</span>
        </div>
      )}
    </section>
  );
}

type MetricCardProps = { label: string; detail: string; icon: string };
export function MetricCard({ label, detail, icon }: MetricCardProps) {
  return (
    <Card className="metric-card rounded-2xl border border-default-200 bg-surface shadow-sm">
      <Card.Content className="flex flex-col gap-4 p-5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-bold text-base-content/60">{label}</span>
          <span className="grid size-9 place-items-center rounded-xl bg-primary/10 text-base font-bold text-primary" aria-hidden="true">{icon}</span>
        </div>
        <div className="metric-value text-[2rem] font-extrabold text-base-content/35" aria-label="Data unavailable">—</div>
        <div className="flex items-center gap-2 text-[10px] text-base-content/50">
          <span className="size-1.5 rounded-full bg-base-300" />{detail}
        </div>
      </Card.Content>
    </Card>
  );
}

type SectionPanelProps = { title: string; description?: string; status?: ReactNode; children: ReactNode };
export function SectionPanel({ title, description, status, children }: SectionPanelProps) {
  return (
    <Card className="rounded-2xl border border-default-200 bg-surface shadow-sm">
      <Card.Content className="p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-sm font-extrabold">{title}</h2>
            {description && <p className="mt-1 text-xs text-base-content/55">{description}</p>}
          </div>
          {status}
        </div>
        {children}
      </Card.Content>
    </Card>
  );
}

type EmptyStateProps = { icon: string; title: string; description: string; footer?: ReactNode; compact?: boolean };
export function EmptyState({ icon, title, description, footer, compact = false }: EmptyStateProps) {
  return (
    <div className={`soft-grid mt-3 flex flex-col items-center justify-center rounded-2xl border border-dashed border-base-300 px-6 text-center ${compact ? "py-8" : "min-h-[250px]"}`}>
      <div className="mb-3 grid size-12 place-items-center rounded-2xl border border-base-300 bg-base-100 text-2xl text-base-content/35 shadow-sm" aria-hidden="true">{icon}</div>
      <h3 className="text-sm font-bold">{title}</h3>
      <p className="mt-2 max-w-sm text-xs leading-5 text-base-content/55">{description}</p>
      {footer && <div className="mt-4">{footer}</div>}
    </div>
  );
}
