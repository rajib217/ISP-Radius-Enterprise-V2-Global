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
  downloadInvoicePdf, getInvoice, getInvoiceOutstandingBalance, getInvoiceCreditNotes,
  getInvoiceDebitNotes, OperatorApiError, type InvoiceDetail,
  type InvoiceOutstandingBalance, type InvoiceAdjustmentNotePage,
} from "../../../lib/operator-api";

function amount(value: string, currency: string): string {
  return value + " " + currency;
}

function InvoiceWorkspace() {
  const params = useParams<{ invoiceId: string }>();
  const invoiceId = params.invoiceId;
  const [invoice, setInvoice] = useState<InvoiceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pdfLoading, setPdfLoading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [balance, setBalance] = useState<InvoiceOutstandingBalance | null>(null);
  const [creditNotes, setCreditNotes] = useState<InvoiceAdjustmentNotePage | null>(null);
  const [debitNotes, setDebitNotes] = useState<InvoiceAdjustmentNotePage | null>(null);
  const [financialLoading, setFinancialLoading] = useState(false);
  const [financialError, setFinancialError] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      setInvoice(await getInvoice(invoiceId, signal));
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "Invoice details could not be loaded.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [invoiceId]);

  useEffect(() => {
    const controller = new AbortController();
    void Promise.resolve().then(() => load(controller.signal));
    return () => controller.abort();
  }, [load]);

  useEffect(() => {
    if (!invoice || invoice.status !== "issued") {
      setBalance(null);
      setCreditNotes(null);
      setDebitNotes(null);
      setFinancialError(null);
      return;
    }
    const controller = new AbortController();
    setFinancialLoading(true);
    setFinancialError(null);
    void Promise.allSettled([
      getInvoiceOutstandingBalance(invoiceId, controller.signal),
      getInvoiceCreditNotes(invoiceId, controller.signal),
      getInvoiceDebitNotes(invoiceId, controller.signal),
    ]).then(([balanceResult, creditResult, debitResult]) => {
      if (controller.signal.aborted) return;
      if (balanceResult.status === "fulfilled") setBalance(balanceResult.value);
      else setFinancialError("Outstanding balance is currently unavailable.");
      if (creditResult.status === "fulfilled") setCreditNotes(creditResult.value);
      else setFinancialError("Credit note history is currently unavailable.");
      if (debitResult.status === "fulfilled") setDebitNotes(debitResult.value);
      else setFinancialError("Debit note history is currently unavailable.");
    }).finally(() => {
      if (!controller.signal.aborted) setFinancialLoading(false);
    });
    return () => controller.abort();
  }, [invoice, invoiceId]);

  async function exportPdf() {
    setPdfLoading(true);
    setPdfError(null);
    try {
      const blob = await downloadInvoicePdf(invoiceId);
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      const safeNumber = (invoice?.invoice_number ?? invoiceId).replace(/[^a-zA-Z0-9._-]/g, "_");
      anchor.href = objectUrl;
      anchor.download = safeNumber + ".pdf";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(objectUrl);
    } catch (reason) {
      setPdfError(reason instanceof OperatorApiError ? reason.message : "The invoice PDF could not be downloaded.");
    } finally {
      setPdfLoading(false);
    }
  }

  const statusColor = invoice?.status === "issued" ? "success" : invoice?.status === "void" ? "warning" : "default";

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8 print:hidden">
        <div className="flex-1">
          <Link href={invoice ? "/subscribers/" + invoice.subscriber_id : "/subscribers"} className="text-xs font-semibold text-primary hover:underline">← Subscriber workspace</Link>
          <div className="mt-1 text-sm font-bold">Invoice workspace</div>
        </div>
        <div className="flex items-center gap-2 sm:gap-3"><Chip size="sm" variant="soft">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
      </header>
      <main className="document-workspace mx-auto w-full max-w-[1180px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
        {loading && !invoice && <div className="rounded-2xl border border-default-200 p-8 text-sm text-base-content/60">Loading invoice snapshot…</div>}
        {error && <Alert className="mb-5" status="danger"><Alert.Indicator /><Alert.Content><Alert.Title>Invoice unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
        {invoice && <>
          <PageHeading
            eyebrow="BILLING / INVOICE"
            title={invoice.invoice_number ?? "Draft invoice"}
            description="Read-only view of the stored invoice record and its ordered line snapshots."
            aside={invoice.issue_date ? "Issued " + invoice.issue_date : "Not yet issued"}
          />
          <div className="mb-6 flex flex-wrap items-center justify-between gap-3 print:hidden">
            <div className="flex items-center gap-2">
              <Chip size="sm" color={statusColor} variant="soft">{invoice.status.toUpperCase()}</Chip>
              <span className="text-xs text-base-content/55">Invoice ID: <span className="font-mono">{invoice.id}</span></span>
            </div>
            <div className="flex flex-wrap gap-2"><button type="button" className="rounded-xl border border-default-300 px-4 py-2 text-sm font-semibold hover:bg-default-100" onClick={() => window.print()}>Print this page</button><Button variant="primary" isDisabled={invoice.status === "draft" || pdfLoading} onPress={exportPdf}>
              {pdfLoading ? "Preparing PDF…" : "Download printable PDF"}
            </Button></div>
          </div>
          {pdfError && <Alert className="mb-5" status="danger"><Alert.Indicator /><Alert.Content><Alert.Title>PDF export failed</Alert.Title><Alert.Description>{pdfError}</Alert.Description></Alert.Content></Alert>}
          {invoice.status === "draft" && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Draft invoice</Alert.Title><Alert.Description>A printable issued invoice is available only after the invoice has been formally issued.</Alert.Description></Alert.Content></Alert>}
          {invoice.status === "void" && <Alert className="mb-5" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Voided invoice</Alert.Title><Alert.Description>This invoice remains part of the permanent billing record. The downloadable PDF is marked VOID and retains the original issued amounts.</Alert.Description></Alert.Content></Alert>}
          <div className="grid gap-5 lg:grid-cols-2">
            <SectionPanel title="Bill to" description="Customer identity copied from the invoice snapshot.">
              <div className="font-semibold">{invoice.customer_name}</div>
              <div className="mt-1 font-mono text-sm text-base-content/65">{invoice.customer_username}</div>
              <div className="mt-4 text-xs text-base-content/50">Subscriber ID</div>
              <div className="mt-1 break-all font-mono text-xs">{invoice.subscriber_id}</div>
            </SectionPanel>
            <SectionPanel title="Invoice dates" description="Dates retained on the invoice record.">
              <dl className="grid grid-cols-2 gap-4 text-sm">
                <div><dt className="text-xs text-base-content/55">Issue date</dt><dd className="mt-1 font-semibold">{invoice.issue_date ?? "Not issued"}</dd></div>
                <div><dt className="text-xs text-base-content/55">Due date</dt><dd className="mt-1 font-semibold">{invoice.due_date}</dd></div>
                <div><dt className="text-xs text-base-content/55">Service period start</dt><dd className="mt-1 font-semibold">{invoice.service_period_start ?? "Not provided"}</dd></div>
                <div><dt className="text-xs text-base-content/55">Service period end</dt><dd className="mt-1 font-semibold">{invoice.service_period_end ?? "Not provided"}</dd></div>
              </dl>
            </SectionPanel>
          </div>
          <div className="mt-5">
            <SectionPanel title="Invoice line items" description="Line values are displayed exactly as stored. No prices, tax or totals are recalculated in this workspace.">
              {invoice.lines.length ? <div className="overflow-x-auto">
                <table className="w-full min-w-[720px] text-left text-sm">
                  <thead><tr className="border-b border-default-200 text-xs text-base-content/55">
                    <th className="px-3 py-3 font-medium">#</th><th className="px-3 py-3 font-medium">Description</th><th className="px-3 py-3 text-right font-medium">Quantity</th><th className="px-3 py-3 text-right font-medium">Unit price</th><th className="px-3 py-3 text-right font-medium">Discount</th><th className="px-3 py-3 text-right font-medium">Tax</th><th className="px-3 py-3 text-right font-medium">Line total</th>
                  </tr></thead>
                  <tbody>{invoice.lines.map((line) => <tr key={line.id} className="border-b border-default-100 last:border-0">
                    <td className="px-3 py-3 text-xs text-base-content/55">{line.line_number}</td>
                    <td className="px-3 py-3"><div className="font-semibold">{line.description}</div>{(line.plan_name || line.plan_code) && <div className="mt-1 text-xs text-base-content/55">{[line.plan_name, line.plan_code].filter(Boolean).join(" · ")}</div>}</td>
                    <td className="px-3 py-3 text-right tabular-nums">{line.quantity}</td>
                    <td className="px-3 py-3 text-right tabular-nums">{amount(line.unit_price, line.currency)}</td>
                    <td className="px-3 py-3 text-right tabular-nums">{amount(line.discount_amount, line.currency)}</td>
                    <td className="px-3 py-3 text-right tabular-nums">{amount(line.tax_amount, line.currency)}<div className="text-xs text-base-content/45">{line.tax_rate}</div></td>
                    <td className="px-3 py-3 text-right font-semibold tabular-nums">{amount(line.line_total, line.currency)}</td>
                  </tr>)}</tbody>
                </table>
              </div> : <p className="text-sm text-base-content/55">No invoice lines are recorded.</p>}
              <div className="ml-auto mt-5 w-full max-w-sm space-y-3 border-t border-default-200 pt-4 text-sm">
                <div className="flex justify-between gap-4"><span className="text-base-content/60">Subtotal</span><span className="font-medium tabular-nums">{amount(invoice.subtotal, invoice.currency)}</span></div>
                <div className="flex justify-between gap-4"><span className="text-base-content/60">Discount</span><span className="font-medium tabular-nums">{amount(invoice.discount_total, invoice.currency)}</span></div>
                <div className="flex justify-between gap-4"><span className="text-base-content/60">Tax</span><span className="font-medium tabular-nums">{amount(invoice.tax_total, invoice.currency)}</span></div>
                <div className="flex justify-between gap-4 border-t border-default-200 pt-3 text-base"><span className="font-bold">Invoice total</span><span className="font-extrabold tabular-nums">{amount(invoice.total, invoice.currency)}</span></div>
              </div>
            </SectionPanel>
          </div>
          {invoice.status === "void" && <div className="mt-5"><SectionPanel title="Void record" description="Recorded void metadata. Original invoice amounts remain unchanged.">
            <div className="text-sm"><span className="text-base-content/55">Voided at: </span><span className="font-semibold">{invoice.voided_at ?? "Not provided"}</span></div>
            <div className="mt-2 text-sm"><span className="text-base-content/55">Reason: </span>{invoice.void_reason ?? "Not provided"}</div>
          </SectionPanel></div>}
          {invoice.status === "issued" && <div className="mt-5">
            <SectionPanel title="Financial position" description="Server-calculated outstanding balance and posted invoice adjustments. Values are read-only and are not recalculated in the browser.">
              {financialLoading && <p className="text-sm text-base-content/55">Loading financial position…</p>}
              {financialError && <Alert className="mb-4" status="warning"><Alert.Indicator /><Alert.Content><Alert.Title>Some financial data is unavailable</Alert.Title><Alert.Description>{financialError}</Alert.Description></Alert.Content></Alert>}
              {balance && <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Invoice total</div><div className="mt-2 text-lg font-bold tabular-nums">{amount(balance.invoice_total, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Allocated payments</div><div className="mt-2 text-lg font-bold tabular-nums">{amount(balance.allocated_amount, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Credit notes</div><div className="mt-2 text-lg font-bold tabular-nums">{amount(balance.credited_amount, balance.currency)}</div></div>
                <div className="rounded-xl border border-default-200 p-4"><div className="text-xs text-base-content/55">Outstanding</div><div className="mt-2 text-lg font-extrabold tabular-nums">{amount(balance.outstanding_amount, balance.currency)}</div></div>
              </div>}
              {balance && Number(balance.debited_amount) > 0 && <p className="mt-3 text-xs text-base-content/55">Debit notes added: {amount(balance.debited_amount, balance.currency)}. Outstanding balance includes debit notes.</p>}
              <div className="mt-6 grid gap-5 lg:grid-cols-2">
                <div>
                  <h3 className="text-sm font-bold">Credit notes <span className="ml-1 text-xs font-normal text-base-content/50">({creditNotes?.total ?? 0})</span></h3>
                  {!creditNotes?.items.length ? <p className="mt-2 text-sm text-base-content/55">{financialLoading ? "Loading…" : "No credit notes recorded."}</p> : <ul className="mt-3 divide-y divide-default-100">{creditNotes.items.map((note) => <li key={note.id} className="py-3"><div className="flex justify-between gap-3 text-sm"><span className="font-semibold">{note.credit_note_number ?? "Credit note"}</span><span className="font-semibold tabular-nums">{amount(note.amount, note.currency)}</span></div><p className="mt-1 text-xs text-base-content/55">{note.issued_at} · {note.reason}</p></li>)}</ul>}
                </div>
                <div>
                  <h3 className="text-sm font-bold">Debit notes <span className="ml-1 text-xs font-normal text-base-content/50">({debitNotes?.total ?? 0})</span></h3>
                  {!debitNotes?.items.length ? <p className="mt-2 text-sm text-base-content/55">{financialLoading ? "Loading…" : "No debit notes recorded."}</p> : <ul className="mt-3 divide-y divide-default-100">{debitNotes.items.map((note) => <li key={note.id} className="py-3"><div className="flex justify-between gap-3 text-sm"><span className="font-semibold">{note.debit_note_number ?? "Debit note"}</span><span className="font-semibold tabular-nums">{amount(note.amount, note.currency)}</span></div><p className="mt-1 text-xs text-base-content/55">{note.issued_at} · {note.reason}</p></li>)}</ul>}
                </div>
              </div>
            </SectionPanel>
          </div>}
          <p className="mt-5 text-xs text-base-content/50 print:mt-8">Read-only financial document. Payment status, allocations, credit/debit notes and refunds remain in the subscriber billing history. This view does not create or modify financial records.</p>
        </>}
      </main>
    </div>
  );
}

export default function InvoiceDetailPage() {
  return <OperatorSessionGate><InvoiceWorkspace /></OperatorSessionGate>;
}
