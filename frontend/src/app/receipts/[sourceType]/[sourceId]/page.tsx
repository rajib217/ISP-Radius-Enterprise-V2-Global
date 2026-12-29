"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { Alert, Button, Chip } from "@heroui/react";
import { OperatorSessionGate } from "../../../../components/operator-session-gate";
import { OperatorAccountMenu } from "../../../../components/operator-account-menu";
import { ThemeToggle } from "../../../../components/operator-theme-toggle";
import { PageHeading, SectionPanel } from "../../../../components/operator-design-system";
import {
  downloadReceiptPdf, formatTimestamp, getPaymentReceipt, getRefundReceipt,
  OperatorApiError, type ReceiptDetail,
} from "../../../../lib/operator-api";

function ReceiptWorkspace() {
  const params = useParams<{ sourceType: string; sourceId: string }>();
  const sourceType = params.sourceType;
  const sourceId = params.sourceId;
  const [receipt, setReceipt] = useState<ReceiptDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pdfLoading, setPdfLoading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);

  const load = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      if (sourceType !== "payment" && sourceType !== "refund") {
        throw new OperatorApiError(404, "Receipt source type is not supported.");
      }
      const result = sourceType === "payment"
        ? await getPaymentReceipt(sourceId, signal)
        : await getRefundReceipt(sourceId, signal);
      setReceipt(result);
    } catch (reason) {
      if (reason instanceof DOMException && reason.name === "AbortError") return;
      setError(reason instanceof OperatorApiError ? reason.message : "Receipt details could not be loaded.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [sourceId, sourceType]);

  useEffect(() => {
    const controller = new AbortController();
    void Promise.resolve().then(() => load(controller.signal));
    return () => controller.abort();
  }, [load]);

  async function exportPdf() {
    if (!receipt) return;
    setPdfLoading(true);
    setPdfError(null);
    try {
      const blob = await downloadReceiptPdf(receipt.id);
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = receipt.receipt_number.replace(/[^a-zA-Z0-9._-]/g, "_") + ".pdf";
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      URL.revokeObjectURL(objectUrl);
    } catch (reason) {
      setPdfError(reason instanceof OperatorApiError ? reason.message : "The receipt PDF could not be downloaded.");
    } finally {
      setPdfLoading(false);
    }
  }

  const isRefund = receipt?.source_type === "refund";

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-20 flex min-h-[72px] items-center border-b border-default-200 bg-surface/95 px-5 backdrop-blur-xl sm:px-8 print:hidden">
        <div className="flex-1">
          <Link href="/subscribers" className="text-xs font-semibold text-primary hover:underline">← Subscriber directory</Link>
          <div className="mt-1 text-sm font-bold">Receipt workspace</div>
        </div>
        <div className="flex items-center gap-2 sm:gap-3"><Chip size="sm" variant="soft">READ ONLY</Chip><ThemeToggle /><OperatorAccountMenu /></div>
      </header>
      <main className="document-workspace mx-auto w-full max-w-[1080px] px-4 py-7 sm:px-7 lg:px-9 lg:py-9">
        {loading && !receipt && <div className="rounded-2xl border border-default-200 p-8 text-sm text-base-content/60">Loading immutable receipt snapshot…</div>}
        {error && <Alert className="mb-5" status="danger"><Alert.Indicator /><Alert.Content><Alert.Title>Receipt unavailable</Alert.Title><Alert.Description>{error}</Alert.Description></Alert.Content></Alert>}
        {receipt && <>
          <PageHeading
            eyebrow={isRefund ? "BILLING / REFUND RECEIPT" : "BILLING / PAYMENT RECEIPT"}
            title={receipt.receipt_number}
            description="Read-only reproduction of the stored receipt record."
            aside={"Issued " + formatTimestamp(receipt.issued_at)}
          />
          <div className="mb-6 flex flex-wrap items-center justify-between gap-3 print:hidden">
            <Chip size="sm" color={isRefund ? "warning" : "success"} variant="soft">{isRefund ? "REFUND RECEIPT" : "PAYMENT RECEIPT"}</Chip>
            <div className="flex flex-wrap gap-2"><button type="button" className="rounded-xl border border-default-300 px-4 py-2 text-sm font-semibold hover:bg-default-100" onClick={() => window.print()}>Print this page</button><Button variant="primary" isDisabled={pdfLoading} onPress={exportPdf}>{pdfLoading ? "Preparing PDF…" : "Download receipt PDF"}</Button></div>
          </div>
          {pdfError && <Alert className="mb-5" status="danger"><Alert.Indicator /><Alert.Content><Alert.Title>PDF export failed</Alert.Title><Alert.Description>{pdfError}</Alert.Description></Alert.Content></Alert>}
          <div className="grid gap-5 lg:grid-cols-2">
            <SectionPanel title="Receipt amount" description="The amount and currency recorded on the immutable receipt.">
              <div className="text-3xl font-extrabold tabular-nums">{receipt.amount} <span className="text-lg">{receipt.currency}</span></div>
              <div className="mt-3 text-xs text-base-content/55">Source type: {receipt.source_type}</div>
              <div className="mt-1 text-xs text-base-content/55">Source transaction time: {formatTimestamp(receipt.source_occurred_at)}</div>
            </SectionPanel>
            <SectionPanel title="Subscriber snapshot" description="Customer details copied when this receipt was issued.">
              <div className="font-semibold">{receipt.subscriber_name_snapshot}</div>
              <div className="mt-1 font-mono text-sm text-base-content/65">{receipt.subscriber_username_snapshot}</div>
              <div className="mt-4 text-xs text-base-content/55">Payer</div>
              <div className="mt-1 text-sm">{receipt.payer_name_snapshot ?? "Not provided"}</div>
              <div className="mt-4 break-all text-xs text-base-content/45">Subscriber ID: {receipt.subscriber_id}</div>
            </SectionPanel>
            <SectionPanel title="Payment or refund details" description="Source event metadata retained on the receipt.">
              <dl className="grid gap-4 sm:grid-cols-2">
                <div><dt className="text-xs text-base-content/55">Channel</dt><dd className="mt-1 text-sm font-semibold">{receipt.channel?.replaceAll("_", " ") ?? "Not provided"}</dd></div>
                <div><dt className="text-xs text-base-content/55">Provider</dt><dd className="mt-1 text-sm font-semibold">{receipt.provider ?? "Not provided"}</dd></div>
                <div><dt className="text-xs text-base-content/55">External transaction</dt><dd className="mt-1 break-all text-sm">{receipt.external_transaction_id ?? "Not provided"}</dd></div>
                <div><dt className="text-xs text-base-content/55">Source reference</dt><dd className="mt-1 break-all text-sm">{receipt.source_reference ?? "Not provided"}</dd></div>
                <div className="sm:col-span-2"><dt className="text-xs text-base-content/55">Reason / description</dt><dd className="mt-1 text-sm">{receipt.source_reason ?? "Not provided"}</dd></div>
              </dl>
            </SectionPanel>
            <SectionPanel title="Issuance record" description="Receipt identity and accounting reference.">
              <dl className="grid gap-4">
                <div><dt className="text-xs text-base-content/55">Receipt ID</dt><dd className="mt-1 break-all font-mono text-xs">{receipt.id}</dd></div>
                <div><dt className="text-xs text-base-content/55">Issued by operator</dt><dd className="mt-1 break-all font-mono text-xs">{receipt.issued_by}</dd></div>
                <div><dt className="text-xs text-base-content/55">Linked journal entry</dt><dd className="mt-1 break-all font-mono text-xs">{receipt.journal_entry_id}</dd></div>
              </dl>
            </SectionPanel>
          </div>
          <p className="mt-5 text-xs text-base-content/50 print:mt-8">This document reproduces the immutable receipt record. It is not a tax invoice or a jurisdiction-specific fiscal receipt. Reprinting does not create or modify payment, refund or journal records.</p>
        </>}
      </main>
    </div>
  );
}

export default function ReceiptDetailPage() {
  return <OperatorSessionGate><ReceiptWorkspace /></OperatorSessionGate>;
}
