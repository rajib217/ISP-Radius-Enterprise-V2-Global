"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getPortalInvoice, PortalInvoiceDetail, SubscriberPortalError } from "../../../../lib/subscriber-portal-api";

function amount(value: string | number | undefined, currency: string | undefined) {
  if (value === undefined || value === null) return "—";
  const n = Number(value);
  return Number.isFinite(n) ? new Intl.NumberFormat(undefined, { style: "currency", currency: currency || "BDT" }).format(n) : String(value);
}
function date(value: string | null | undefined) {
  if (!value) return "—";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(d);
}

export default function PortalInvoiceDetailPage() {
  const params = useParams<{ invoiceId: string }>();
  const router = useRouter();
  const [invoice, setInvoice] = useState<PortalInvoiceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    getPortalInvoice(params.invoiceId)
      .then((result) => { if (alive) setInvoice(result); })
      .catch((reason: unknown) => {
        if (!alive) return;
        if (reason instanceof SubscriberPortalError && reason.status === 401) router.replace("/portal/login");
        else setError(reason instanceof Error ? reason.message : "Unable to load this invoice.");
      })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [params.invoiceId, router]);

  return <main className="min-h-screen bg-[#f4f7fb] px-5 py-8 text-slate-900 sm:px-8"><div className="mx-auto max-w-5xl">
    <Link href="/portal/invoices" className="text-sm font-semibold text-blue-700">← All invoices</Link>
    {loading ? <div className="mt-7 rounded-2xl border border-slate-200 bg-white p-8 text-sm text-slate-400">Loading invoice…</div>
      : error ? <p role="alert" className="mt-7 rounded-xl bg-rose-50 p-5 text-sm text-rose-700">{error}</p>
      : invoice ? <>
        <div className="mt-6 flex flex-wrap items-start justify-between gap-4"><div><p className="text-xs font-bold uppercase tracking-[.16em] text-blue-700">Billing document</p><h1 className="mt-2 text-3xl font-semibold tracking-tight">{invoice.invoice_number || "Invoice"}</h1><p className="mt-2 text-sm text-slate-500">Issued {date(invoice.issue_date || invoice.issued_at)} · Due {date(invoice.due_date)}</p></div><a href={"/subscriber-portal/invoices/" + encodeURIComponent(invoice.id) + "/pdf"} className="rounded-xl bg-blue-700 px-4 py-3 text-sm font-bold text-white hover:bg-blue-800">Download PDF ↓</a></div>
        {invoice.status === "void" && <p className="mt-5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">This invoice has been voided. {invoice.void_reason || ""}</p>}
        <section className="mt-7 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"><div className="grid gap-5 sm:grid-cols-2"><div><p className="text-xs text-slate-400">Billed to</p><p className="mt-1 font-semibold">{invoice.customer_name || "Subscriber"}</p><p className="mt-1 text-sm text-slate-500">{invoice.customer_username || ""}</p></div><div><p className="text-xs text-slate-400">Service period</p><p className="mt-1 text-sm font-semibold">{date(invoice.service_period_start)} – {date(invoice.service_period_end)}</p></div></div>
          <div className="mt-7 overflow-x-auto"><table className="w-full min-w-[560px] text-left text-sm"><thead><tr className="border-b border-slate-100 text-xs text-slate-400"><th className="py-3 pr-4 font-semibold">Description</th><th className="px-3 py-3 text-right font-semibold">Qty</th><th className="px-3 py-3 text-right font-semibold">Unit price</th><th className="px-3 py-3 text-right font-semibold">Tax</th><th className="py-3 pl-3 text-right font-semibold">Total</th></tr></thead><tbody className="divide-y divide-slate-100">{(invoice.lines || []).map((line) => <tr key={line.id}><td className="py-4 pr-4"><p className="font-semibold">{line.description || line.plan_name || "Service"}</p>{line.plan_name && line.description && <p className="mt-1 text-xs text-slate-400">{line.plan_name}</p>}</td><td className="px-3 py-4 text-right">{line.quantity ?? "—"}</td><td className="px-3 py-4 text-right">{amount(line.unit_price, line.currency || invoice.currency)}</td><td className="px-3 py-4 text-right">{amount(line.tax_amount, line.currency || invoice.currency)}</td><td className="py-4 pl-3 text-right font-semibold">{amount(line.line_total, line.currency || invoice.currency)}</td></tr>)}</tbody></table></div>
          <div className="ml-auto mt-6 max-w-sm space-y-3 text-sm"><div className="flex justify-between text-slate-500"><span>Subtotal</span><span>{amount(invoice.subtotal, invoice.currency)}</span></div><div className="flex justify-between text-slate-500"><span>Discount</span><span>{amount(invoice.discount_total, invoice.currency)}</span></div><div className="flex justify-between text-slate-500"><span>Tax</span><span>{amount(invoice.tax_total, invoice.currency)}</span></div><div className="flex justify-between border-t border-slate-200 pt-4 text-base font-bold"><span>Amount due</span><span>{amount(invoice.total, invoice.currency)}</span></div></div>
        </section>
      </> : null}
  </div></main>;
}
