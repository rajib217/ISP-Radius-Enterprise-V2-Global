"use client";

import { useCallback, useEffect, useState } from "react";
import { Button, Card, Chip } from "@heroui/react";
import { formatTimestamp, getSessionSummary, getSubscriberDirectory } from "../lib/operator-api";

type MetricState = {
  subscribers: number | null;
  online: number | null;
  loading: boolean;
  subscribersUnavailable: boolean;
  sessionsUnavailable: boolean;
  updatedAt: string | null;
};

const initialState: MetricState = {
  subscribers: null, online: null, loading: true,
  subscribersUnavailable: false, sessionsUnavailable: false, updatedAt: null,
};

function Metric({
  label, value, detail, icon, unavailable, loading,
}: {
  label: string; value: number | null; detail: string; icon: string;
  unavailable: boolean; loading: boolean;
}) {
  const display = loading ? "…" : unavailable || value === null ? "—" : value.toLocaleString();
  return (
    <Card className="metric-card rounded-2xl border border-default-200 bg-surface shadow-sm">
      <Card.Content className="flex flex-col gap-4 p-5">
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-bold text-base-content/60">{label}</span>
          <span className="grid size-9 place-items-center rounded-xl bg-primary/10 text-base font-bold text-primary" aria-hidden="true">{icon}</span>
        </div>
        <div className="metric-value text-[2rem] font-extrabold text-base-content" aria-live="polite">{display}</div>
        <div className="flex items-center gap-2 text-[10px] text-base-content/50">
          <span className={`size-1.5 rounded-full ${unavailable ? "bg-warning" : "bg-success"}`} />
          {unavailable ? "API data unavailable" : detail}
        </div>
      </Card.Content>
    </Card>
  );
}

export function OperatorOverviewMetrics() {
  const [state, setState] = useState<MetricState>(initialState);

  const loadMetrics = useCallback(async (signal?: AbortSignal): Promise<Omit<MetricState, "loading"> | null> => {
    const [subscriberResult, sessionResult] = await Promise.allSettled([
      getSubscriberDirectory({ limit: 1, offset: 0 }, signal),
      getSessionSummary(signal),
    ]);
    if (signal?.aborted) return null;
    return {
      subscribers: subscriberResult.status === "fulfilled" ? subscriberResult.value.total : null,
      online: sessionResult.status === "fulfilled" ? sessionResult.value.online : null,
      subscribersUnavailable: subscriberResult.status === "rejected",
      sessionsUnavailable: sessionResult.status === "rejected",
      updatedAt: new Date().toISOString(),
    };
  }, []);

  const refresh = useCallback(() => {
    setState((current) => ({ ...current, loading: true }));
    void loadMetrics().then((result) => {
      if (result) setState({ ...result, loading: false });
    });
  }, [loadMetrics]);

  useEffect(() => {
    const controller = new AbortController();
    void loadMetrics(controller.signal).then((result) => {
      if (result) setState({ ...result, loading: false });
    });
    return () => controller.abort();
  }, [loadMetrics]);

  const anyUnavailable = state.subscribersUnavailable || state.sessionsUnavailable;
  return (
    <section aria-label="Operational metrics" className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="text-xs text-base-content/50" aria-live="polite">
          {state.updatedAt ? `Last updated ${formatTimestamp(state.updatedAt)}` : "Loading authenticated operational data"}
        </div>
        <div className="flex items-center gap-2">
          {anyUnavailable && <Chip color="warning" size="sm" variant="soft">PARTIAL DATA</Chip>}
          <Button size="sm" variant="secondary" isDisabled={state.loading} onPress={() => void refresh()}>
            {state.loading ? "Refreshing…" : "Refresh metrics"}
          </Button>
        </div>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 2xl:grid-cols-4">
        <Metric label="Subscribers" value={state.subscribers} detail="Tenant-scoped subscriber directory" icon="◎" unavailable={state.subscribersUnavailable} loading={state.loading} />
        <Metric label="Online sessions" value={state.online} detail="Live RADIUS accounting summary" icon="⌁" unavailable={state.sessionsUnavailable} loading={state.loading} />
        <Metric label="Network availability" value={null} detail="BNG, NAS and OLT health not integrated" icon="⌘" unavailable loading={false} />
        <Metric label="Collections today" value={null} detail="Verified payment summary not integrated" icon="৳" unavailable loading={false} />
      </div>
      {anyUnavailable && (
        <p className="text-xs leading-5 text-warning">
          Some metrics could not be loaded with the current operator permissions or service availability. Unavailable values are not estimated.
        </p>
      )}
    </section>
  );
}
