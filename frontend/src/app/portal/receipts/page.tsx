"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { getPortalSession, listPortalReceipts, PortalReceipt, SubscriberPortalError } from "../../../lib/subscriber-portal-api";

export default function PortalReceiptsPage() {
  const router = useRouter();
  const [items, setItems] = useState<PortalReceipt[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let alive = true;
    Promise.resolve().then(() => { if (alive) { setLoading(true); setError(""); } return Promise.all([getPortalSession(), listPortalReceipts(10, offset)]); }).then(([, page]) => { if (alive) { setItems(page.items || []); setTotal(page.total || 0); } })
      .catch((reason: unknown) => { if (!alive) return; if (reason instanceof SubscriberPortalError && reason.status === 401) router.replace("/portal/login"); else setError(reason instanceof Error ? reason.message : "Unable to load receipts."); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [router, offset]);
  return <main className="min-h-screen bg-[#f4f7fb] px-5 py-8 text-slate-900 sm:px-8"><div className="mx-auto max-w-5xl"><Link href="/portal" className="text-sm font-semibold text-blue-700">← Account overview</Link><h1 className="mt-5 text-3xl font-semibold tracking-tight">Your receipts</h1><p className="mt-2 text-sm text-slate-500">Confirmed payment and refund records for your account.</p>{error && <p role="alert" className="mt-5 rounded-xl bg-rose-50 p-4 text-sm text-rose-700">{error}</p>}<section className="mt-7 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">{loading ? <p className="p-7 text-sm text-slate-400">Loading receipts…</p> : items.length === 0 ? <p className="p-7 text-sm text-slate-500">No receipts found.</p> : <div className="divide-y divide-slate-100">{items.map((item) => <article key={item.id} className="flex flex-wrap items-center justify-between gap-4 p-5"><div><Link href={`/portal/receipts/${encodeURIComponent(item.id)}`} className="text-sm font-bold text-blue-800 hover:underline">{item.receipt_number || `Receipt ${item.id.slice(0,8)}`}</Link><p className="mt-1 text-xs text-slate-400">Issued {item.issued_at ? new Date(item.issued_at).toLocaleDateString() : "—"}</p></div><div className="flex items-center gap-4"><div className="text-right"><p className="text-sm font-bold">{item.amount ?? "—"} {item.currency || ""}</p><p className="text-xs capitalize text-slate-400">{item.status || "Recorded"}</p></div><a href={`/subscriber-portal/receipts/${encodeURIComponent(item.id)}/pdf`} target="_blank" rel="noreferrer" className="rounded-lg border border-slate-200 px-3 py-2 text-xs font-bold text-blue-700 hover:bg-blue-50">PDF ↗</a></div></article>)}</div>}</section><nav aria-label="Receipt pages" className="mt-4 flex items-center justify-between"><p className="text-xs text-slate-500">Showing {total === 0 ? 0 : offset + 1}–{Math.min(offset + 10, total)} of {total}</p><div className="flex gap-2"><button type="button" onClick={() => setOffset((value) => Math.max(0, value - 10))} disabled={offset === 0 || loading} className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold disabled:opacity-40">Previous</button><button type="button" onClick={() => setOffset((value) => value + 10)} disabled={offset + 10 >= total || loading} className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs font-semibold disabled:opacity-40">Next</button></div></nav></div></main>;
}
