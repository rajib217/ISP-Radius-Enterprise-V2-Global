"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { getPortalReceipt, PortalReceiptDetail, SubscriberPortalError } from "../../../../lib/subscriber-portal-api";

function date(value: string | null | undefined) {
  if (!value) return "—";
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(d);
}
function amount(value: string | number | undefined, currency: string | undefined) {
  if (value === undefined || value === null) return "—";
  const n = Number(value);
  return Number.isFinite(n) ? new Intl.NumberFormat(undefined, { style: "currency", currency: currency || "BDT" }).format(n) : String(value);
}

export default function PortalReceiptDetailPage() {
  const params = useParams<{ receiptId: string }>();
  const router = useRouter();
  const [receipt, setReceipt] = useState<PortalReceiptDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    getPortalReceipt(params.receiptId)
      .then((result) => { if (alive) setReceipt(result); })
      .catch((reason: unknown) => {
        if (!alive) return;
        if (reason instanceof SubscriberPortalError && reason.status === 401) router.replace("/portal/login");
        else setError(reason instanceof Error ? reason.message : "Unable to load this receipt.");
      })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [params.receiptId, router]);

  return <main className="min-h-screen bg-[#f4f7fb] px-5 py-8 text-slate-900 sm:px-8"><div className="mx-auto max-w-3xl">
    <Link href="/portal/receipts" className="text-sm font-semibold text-blue-700">← All receipts</Link>
    {loading ? <div className="mt-7 rounded-2xl border border-slate-200 bg-white p-8 text-sm text-slate-400">Loading receipt…</div>
      : error ? <p role="alert" className="mt-7 rounded-xl bg-rose-50 p-5 text-sm text-rose-700">{error}</p>
      : receipt ? <>
        <div className="mt-6 flex flex-wrap items-start justify-between gap-4"><div><p className="text-xs font-bold uppercase tracking-[.16em] text-emerald-700">Payment record</p><h1 className="mt-2 text-3xl font-semibold tracking-tight">{receipt.receipt_number || "Receipt"}</h1><p className="mt-2 text-sm text-slate-500">Issued {date(receipt.issued_at)}</p></div><a href={"/subscriber-portal/receipts/" + encodeURIComponent(receipt.id) + "/pdf"} className="rounded-xl bg-blue-700 px-4 py-3 text-sm font-bold text-white hover:bg-blue-800">Download PDF ↓</a></div>
        <section className="mt-7 rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"><div className="rounded-xl bg-emerald-50 p-5"><p className="text-sm font-semibold text-emerald-800">Recorded amount</p><p className="mt-2 text-3xl font-bold text-emerald-950">{amount(receipt.amount, receipt.currency)}</p></div>
          <dl className="mt-6 divide-y divide-slate-100">{[["Receipt number", receipt.receipt_number],["Record type", receipt.source_type],["Payment channel", receipt.channel],["Payment provider", receipt.provider],["Payer", receipt.payer_name_snapshot || receipt.subscriber_name_snapshot],["Reference", receipt.source_reference],["Transaction ID", receipt.external_transaction_id],["Payment date", date(receipt.source_occurred_at)],["Issued date", date(receipt.issued_at)],["Reason", receipt.source_reason]].filter(([, value]) => value !== undefined && value !== null && value !== "").map(([label, value]) => <div key={label as string} className="flex flex-wrap justify-between gap-2 py-4 text-sm"><dt className="text-slate-500">{label}</dt><dd className="max-w-[65%] break-all text-right font-semibold">{value}</dd></div>)}</dl>
        </section>
      </> : null}
  </div></main>;
}
