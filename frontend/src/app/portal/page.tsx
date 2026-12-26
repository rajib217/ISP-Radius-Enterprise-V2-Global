"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { getPortalSession, listPortalInvoices, listPortalReceipts, logoutPortal, PortalInvoice, PortalReceipt, SubscriberPortalError } from "../../lib/subscriber-portal-api";

function money(amount: string | number | undefined, currency: string | undefined) {
  if (amount === undefined || amount === null) return "—";
  const numeric = Number(amount);
  return Number.isFinite(numeric) ? new Intl.NumberFormat(undefined, { style: "currency", currency: currency || "BDT", maximumFractionDigits: 2 }).format(numeric) : String(amount);
}
function date(value: string | null | undefined) {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "—" : new Intl.DateTimeFormat(undefined, { dateStyle: "medium" }).format(parsed);
}

export default function SubscriberPortalHome() {
  const router = useRouter();
  const [invoices, setInvoices] = useState<PortalInvoice[]>([]);
  const [receipts, setReceipts] = useState<PortalReceipt[]>([]);
  const [invoiceTotal, setInvoiceTotal] = useState(0);
  const [receiptTotal, setReceiptTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [signingOut, setSigningOut] = useState(false);

  useEffect(() => {
    let alive = true;
    Promise.all([getPortalSession(), listPortalInvoices(), listPortalReceipts()])
      .then(([, invoicePage, receiptPage]) => {
        if (!alive) return;
        setInvoices(invoicePage.items || []);
        setReceipts(receiptPage.items || []);
        setInvoiceTotal(invoicePage.total || 0);
        setReceiptTotal(receiptPage.total || 0);
      })
      .catch((reason: unknown) => {
        if (!alive) return;
        if (reason instanceof SubscriberPortalError && reason.status === 401) router.replace("/portal/login");
        else setError(reason instanceof Error ? reason.message : "Unable to load your account.");
      })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [router]);

  async function signOut() {
    setSigningOut(true); setError("");
    try { await logoutPortal(); router.replace("/portal/login"); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Could not sign out safely."); setSigningOut(false); }
  }

  return (
    <main className="min-h-screen bg-[#f4f7fb] text-slate-900">
      <header className="border-b border-slate-200/80 bg-white">
        <div className="mx-auto flex max-w-7xl items-center justify-between px-5 py-4 sm:px-8">
          <Link href="/portal" className="flex items-center gap-3"><span className="grid size-10 place-items-center rounded-xl bg-blue-600 font-black text-white">R</span><span><span className="block text-sm font-extrabold tracking-tight">RADIUS Enterprise</span><span className="mt-0.5 block text-[9px] font-bold tracking-[.2em] text-slate-400">MY SUBSCRIBER PORTAL</span></span></Link>
          <div className="flex items-center gap-4"><span className="hidden text-xs font-semibold text-slate-500 sm:block">Secure account access</span><button onClick={signOut} disabled={signingOut} className="rounded-lg border border-slate-200 px-4 py-2 text-xs font-bold text-slate-600 hover:border-slate-300 hover:bg-slate-50 disabled:opacity-50">{signingOut ? "Signing out…" : "Sign out"}</button></div>
        </div>
      </header>
      <div className="mx-auto max-w-7xl px-5 py-10 sm:px-8">
        <div className="mb-9"><p className="text-xs font-bold uppercase tracking-[.18em] text-blue-700">Account overview</p><h1 className="mt-2 text-3xl font-semibold tracking-tight sm:text-4xl">Your service at a glance</h1><p className="mt-3 text-sm text-slate-500">Your invoices and payment records, securely in one place.</p></div>
        {error && <p role="alert" className="mb-6 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">{error}</p>}
        <div className="mb-8 grid gap-4 sm:grid-cols-2">
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"><div className="flex items-center justify-between"><p className="text-sm font-semibold text-slate-500">Invoices</p><span className="grid size-10 place-items-center rounded-xl bg-blue-50 text-lg text-blue-700">▤</span></div><p className="mt-5 text-3xl font-bold">{loading ? "…" : invoiceTotal}</p><p className="mt-1 text-xs text-slate-400">Available billing documents</p></section>
          <section className="rounded-2xl border border-slate-200 bg-white p-6 shadow-sm"><div className="flex items-center justify-between"><p className="text-sm font-semibold text-slate-500">Receipts</p><span className="grid size-10 place-items-center rounded-xl bg-emerald-50 text-lg text-emerald-700">✓</span></div><p className="mt-5 text-3xl font-bold">{loading ? "…" : receiptTotal}</p><p className="mt-1 text-xs text-slate-400">Payment and refund records</p></section>
        </div>
        <section className="mb-7 overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
          <div className="flex items-center justify-between border-b border-slate-100 px-6 py-5"><div><h2 className="font-bold">Recent invoices</h2><p className="mt-1 text-xs text-slate-400">Your latest issued billing documents</p></div><Link href="/portal/invoices" className="text-xs font-bold text-blue-700 hover:text-blue-900">View all →</Link></div>
          {loading ? <div className="p-8 text-sm text-slate-400">Loading your invoices…</div> : invoices.length === 0 ? <div className="p-8 text-sm text-slate-500">No invoices are available yet.</div> : <div className="divide-y divide-slate-100">{invoices.slice(0,5).map((invoice) => <div key={invoice.id} className="flex flex-wrap items-center justify-between gap-3 px-6 py-4"><div><p className="text-sm font-semibold">{invoice.invoice_number || `Invoice ${invoice.id.slice(0,8)}`}</p><p className="mt-1 text-xs text-slate-400">Issued {date(invoice.issue_date || invoice.issued_at)}</p></div><div className="text-right"><p className="text-sm font-bold">{money(invoice.total, invoice.currency)}</p><p className="mt-1 text-xs capitalize text-slate-400">{invoice.status || "Issued"}</p></div></div>)}</div>}
        </section>
        <section className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
          <div className="flex items-center justify-between border-b border-slate-100 px-6 py-5"><div><h2 className="font-bold">Recent receipts</h2><p className="mt-1 text-xs text-slate-400">Confirmed payment and refund records</p></div><Link href="/portal/receipts" className="text-xs font-bold text-blue-700 hover:text-blue-900">View all →</Link></div>
          {loading ? <div className="p-8 text-sm text-slate-400">Loading your receipts…</div> : receipts.length === 0 ? <div className="p-8 text-sm text-slate-500">No receipts are available yet.</div> : <div className="divide-y divide-slate-100">{receipts.slice(0,5).map((receipt) => <div key={receipt.id} className="flex flex-wrap items-center justify-between gap-3 px-6 py-4"><div><p className="text-sm font-semibold">{receipt.receipt_number || `Receipt ${receipt.id.slice(0,8)}`}</p><p className="mt-1 text-xs text-slate-400">Issued {date(receipt.issued_at)}</p></div><div className="text-right"><p className="text-sm font-bold">{money(receipt.amount, receipt.currency)}</p><p className="mt-1 text-xs capitalize text-slate-400">{receipt.status || "Recorded"}</p></div></div>)}</div>}
        </section>
        <p className="mt-8 text-center text-xs text-slate-400">Private subscriber access · Documents are not publicly shareable</p>
      </div>
    </main>
  );
}
