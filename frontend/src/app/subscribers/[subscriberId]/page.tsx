"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../../components/operator-account-menu";
import { ThemeToggle } from "../../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../../components/operator-design-system";
import {
  formatMoney, formatSpeed, formatTimestamp, getSubscriberBillingHistory,
  getSubscriberContactProfile, getSubscriberDetail, OperatorApiError,
  type SubscriberBillingHistory, type SubscriberContactProfile, type SubscriberDetail,
} from "../../../lib/operator-api";

function SubscriberDetailWorkspace() {
  const params = useParams<{ subscriberId: string }>();
  const subscriberId = params.subscriberId;
  const [detail, setDetail] = useState<SubscriberDetail | null>(null);
  const [contact, setContact] = useState<SubscriberContactProfile | null>(null);
  const [billing, setBilling] = useState<SubscriberBillingHistory | null>(null);
  const [billingMessage, setBillingMessage] = useState("Billing history has not been loaded.");
  const [billingOffset, setBillingOffset] = useState(0);
  const [contactMessage, setContactMessage] = useState("Contact profile has not been loaded.");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [auditOffset, setAuditOffset] = useState(0);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [subscriberResult, contactResult, billingResult] = await Promise.allSettled([
        getSubscriberDetail(subscriberId, { eventLimit: 20, eventOffset: auditOffset }, signal),
        getSubscriberContactProfile(subscriberId, signal),
        getSubscriberBillingHistory(subscriberId, { limit: 50, offset: billingOffset }, signal),
      ]);
      if (subscriberResult.status === "rejected") throw subscriberResult.reason;
      setDetail(subscriberResult.value);
      if (contactResult.status === "fulfilled") {
        setContact(contactResult.value);
        setContactMessage("");
      } else {
        setContact(null);
        const reason = contactResult.reason;
        setContactMessage(
          reason instanceof OperatorApiError && reason.status === 403
            ? "Your role does not have permission to view contact profiles."
            : reason instanceof OperatorApiError && reason.status === 404
              ? "No contact profile has been recorded for this subscriber."
              : "Contact profile is currently unavailable.",
        );
      }
      if (billingResult.status === "fulfilled") {
        setBilling(billingResult.value);
        setBillingMessage("");
      } else {
        setBilling(null);
        const reason = billingResult.reason;
        setBillingMessage(
          reason instanceof OperatorApiError && reason.status === 403
            ? "Your role does not have permission to view billing history."
            : reason instanceof OperatorApiError && reason.status === 404
              ? "Subscriber billing history is not available."
              : "Billing history is currently unavailable.",
        );
      }
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "Subscriber details could not be loaded.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [auditOffset, billingOffset, subscriberId]);

  useEffect(() => {
    const controller = new AbortController();
    void Promise.resolve().then(() => load(controller.signal));
    return () => controller.abort();
  }, [load]);

  const subscriber = detail?.subscriber;
  const plan = detail?.service_plan;

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8">
        <div className="flex-1">
          <Link href="/subscribers" className="text-xs font-semibold text-primary hover:underline">← Subscriber directory</Link>
          <div className="mt-1 text-sm font-bold">Subscriber workspace</div>
        </div>
        <div className="flex items-center gap-2 sm:gap-3">
          <Chip size="sm" variant="soft">READ ONLY</Chip>
          <Button size="sm" variant="secondary" isDisabled={loading} onPress={() => void load()}>
            {loading ? "Refreshing…" : "Refresh"}
          </Button>
          <ThemeToggle />
          <OperatorAccountMenu />
        </div>
      </header>
      <main className="mx-auto w-full max-w-[1440px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
        {error && <Alert className="mb-5" status="danger"><Alert.Indicator /><Alert.Content><Alert.Title>Subscriber unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
        {loading && !detail && <div className="rounded-2xl border border-default-200 p-8 text-sm text-base-content/60">Loading subscriber details…</div>}
        {subscriber && plan && <>
          <PageHeading eyebrow="CUSTOMER OPERATIONS / SUBSCRIBER" title={subscriber.full_name} description={subscriber.username} aside={"Created " + formatTimestamp(subscriber.created_at)} />
          <div className="mb-4"><Link href={`/subscribers/${encodeURIComponent(subscriberId)}/statement`} className="inline-flex rounded-xl bg-primary px-4 py-2 text-sm font-semibold text-primary-content hover:opacity-90">Open account statement →</Link></div>
          <div className="mb-6 flex flex-wrap items-center gap-2">
            <Chip size="sm" color={subscriber.status === "active" ? "success" : subscriber.status === "suspended" ? "warning" : "default"} variant="soft">{subscriber.status.toUpperCase()}</Chip>
            <Chip size="sm" variant="soft">Plan: {plan.code}</Chip>
          </div>
          <div className="grid gap-5 xl:grid-cols-2">
            <SectionPanel title="Subscriber profile" description="Basic identity fields from the tenant-scoped subscriber record.">
              <dl className="grid gap-4 sm:grid-cols-2">
                <div><dt className="text-xs text-base-content/55">Full name</dt><dd className="mt-1 font-semibold">{subscriber.full_name}</dd></div>
                <div><dt className="text-xs text-base-content/55">Username</dt><dd className="mt-1 font-mono text-sm">{subscriber.username}</dd></div>
                <div><dt className="text-xs text-base-content/55">Subscriber ID</dt><dd className="mt-1 break-all font-mono text-xs">{subscriber.id}</dd></div>
                <div><dt className="text-xs text-base-content/55">Service status</dt><dd className="mt-1 font-semibold">{subscriber.status}</dd></div>
              </dl>
            </SectionPanel>
            <SectionPanel title="Contact profile" description="Contact details are masked and require the separate contacts:read permission.">
              {contact ? <dl className="grid gap-4 sm:grid-cols-2">
                <div><dt className="text-xs text-base-content/55">Email</dt><dd className="mt-1 font-medium">{contact.email}</dd><dd className="mt-1 text-xs text-base-content/55">{contact.email_verified ? "Verified" : "Not verified"}</dd></div>
                <div><dt className="text-xs text-base-content/55">Phone</dt><dd className="mt-1 font-medium">{contact.phone}</dd><dd className="mt-1 text-xs text-base-content/55">{contact.phone_verified ? "Verified" : "Not verified"}</dd></div>
                <div className="sm:col-span-2 text-xs text-base-content/50">Last updated {formatTimestamp(contact.updated_at)}</div>
              </dl> : <p className="text-sm text-base-content/55">{contactMessage}</p>}
            </SectionPanel>
            <SectionPanel title="Assigned service plan" description="Plan metadata is joined within the authenticated tenant.">
              <div className="flex items-start justify-between gap-4"><div><div className="font-semibold">{plan.name}</div><div className="mt-1 text-xs text-base-content/55">{plan.code}</div></div><div className="text-right font-semibold tabular-nums">{formatMoney(plan.price, plan.currency)}<div className="text-xs font-normal text-base-content/55">every {plan.billing_period_days} days</div></div></div>
              <div className="mt-5 grid grid-cols-2 gap-4 border-t border-default-200 pt-4">
                <div><div className="text-xs text-base-content/55">Download</div><div className="mt-1 font-semibold">{formatSpeed(plan.download_bps)}</div></div>
                <div><div className="text-xs text-base-content/55">Upload</div><div className="mt-1 font-semibold">{formatSpeed(plan.upload_bps)}</div></div>
                <div className="col-span-2 text-xs text-base-content/55">Plan availability: {plan.enabled ? "Enabled" : "Disabled"}</div>
              </div>
            </SectionPanel>
            <SectionPanel title="Audited activity" description="Append-only audit events recorded against this subscriber.">
              {detail.audit_events.length ? <ol className="space-y-4">
                {detail.audit_events.map((event) => <li key={event.id} className="border-l-2 border-default-300 pl-4">
                  <div className="font-semibold text-sm">{event.action.replaceAll(".", " ")}</div>
                  <div className="mt-1 text-xs text-base-content/55">{formatTimestamp(event.created_at)} · {event.actor_kind === "system" ? "System" : event.actor_email ?? "Operator"}</div>
                  {(event.channel || event.status || event.contact_version !== null) && <div className="mt-1 text-xs text-base-content/60">{[event.channel, event.status, event.contact_version !== null ? "Contact version " + event.contact_version : null].filter(Boolean).join(" · ")}</div>}
                </li>)}
              </ol> : <p className="text-sm text-base-content/55">No subscriber-targeted audit events are recorded.</p>}
              <div className="mt-5 flex items-center justify-between border-t border-default-200 pt-4">
                <span className="text-xs text-base-content/50">Newest events first</span>
                <div className="flex gap-2">
                  <Button size="sm" variant="secondary" isDisabled={loading || auditOffset === 0} onPress={() => setAuditOffset((value) => Math.max(0, value - 20))}>Newer</Button>
                  <Button size="sm" variant="secondary" isDisabled={loading || !detail.audit_has_more} onPress={() => setAuditOffset((value) => value + 20)}>Older</Button>
                </div>
              </div>
            </SectionPanel>
          </div>
          <div className="mt-5">
            <SectionPanel title="Billing history" description="Invoices, confirmed payments, refunds, allocations and allocation reversals from immutable tenant billing records.">
              {billing ? <>
                <div className="mb-4 flex flex-wrap gap-2 text-xs text-base-content/55">
                  <span>{billing.total.toLocaleString()} recorded events</span>
                  <span>·</span><span>Newest first</span>
                </div>
                {billing.items.length ? <div className="overflow-x-auto">
                  <table className="w-full min-w-[760px] text-left text-sm">
                    <thead><tr className="border-b border-default-200 text-xs text-base-content/55">
                      <th className="px-3 py-3 font-medium">Date</th><th className="px-3 py-3 font-medium">Type / reference</th><th className="px-3 py-3 font-medium">Status</th><th className="px-3 py-3 font-medium">Channel</th><th className="px-3 py-3 text-right font-medium">Amount</th><th className="px-3 py-3 font-medium">Related / receipt</th>
                    </tr></thead>
                    <tbody>{billing.items.map((event) => <tr key={event.event_type + event.id} className="border-b border-default-100 last:border-0">
                      <td className="whitespace-nowrap px-3 py-3 text-xs text-base-content/65">{formatTimestamp(event.occurred_at)}</td>
                      <td className="px-3 py-3"><div className="font-semibold capitalize">{event.event_type.replaceAll("_", " ")}</div><div className="mt-1 font-mono text-xs text-base-content/55">{event.reference ?? "—"}</div>{event.event_type === "invoice" && <Link href={"/invoices/" + event.id} className="mt-2 inline-flex text-xs font-semibold text-primary hover:underline">View invoice and PDF →</Link>}</td>
                      <td className="px-3 py-3"><Chip size="sm" variant="soft" color={event.status === "confirmed" || event.status === "allocated" ? "success" : event.status === "refunded" || event.status === "reversed" || event.status === "void" ? "warning" : "default"}>{event.status}</Chip></td>
                      <td className="px-3 py-3 text-xs text-base-content/65">{event.channel?.replaceAll("_", " ") ?? "—"}</td>
                      <td className="whitespace-nowrap px-3 py-3 text-right font-semibold tabular-nums">{formatMoney(event.amount, event.currency)}</td>
                      <td className="px-3 py-3 text-xs text-base-content/65">{event.receipt_number ? <Link href={"/receipts/" + event.event_type + "/" + event.id} className="font-semibold text-primary hover:underline">Receipt {event.receipt_number} · PDF</Link> : event.related_reference ?? event.detail ?? "—"}</td>
                    </tr>)}</tbody>
                  </table>
                </div> : <p className="text-sm text-base-content/55">No billing events have been recorded for this subscriber.</p>}
                <div className="mt-4 flex items-center justify-between border-t border-default-200 pt-4">
                  <span className="text-xs text-base-content/50">Showing {billing.items.length} of {billing.total}</span>
                  <div className="flex gap-2">
                    <Button size="sm" variant="secondary" isDisabled={loading || billingOffset === 0} onPress={() => setBillingOffset((value) => Math.max(0, value - 50))}>Newer</Button>
                    <Button size="sm" variant="secondary" isDisabled={loading || !billing.has_more} onPress={() => setBillingOffset((value) => value + 50)}>Older</Button>
                  </div>
                </div>
              </> : <p className="text-sm text-base-content/55">{billingMessage}</p>}
            </SectionPanel>
          </div>
          <p className="mt-5 text-xs text-base-content/50">This workspace is read-only. Subscriber changes, plan changes, credential resets and disconnect actions are not available here.</p>
        </>}
      </main>
    </div>
  );
}

export default function SubscriberDetailPage() {
  return <OperatorSessionGate><SubscriberDetailWorkspace /></OperatorSessionGate>;
}
