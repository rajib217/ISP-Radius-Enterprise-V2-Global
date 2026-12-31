import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("refund ledger client exposes the tenant-scoped posted refund endpoint", async () => {
  const api = await read("../src/lib/operator-api.ts");
  assert.match(api, /export type PaymentRefund =/);
  assert.match(api, /export type PaymentRefundPage =/);
  assert.match(api, /getPaymentRefunds\(/);
  assert.match(api, /\/operator\/payments\/\$\{encodeURIComponent\(paymentId\)\}\/refunds/);
});

test("refund ledger is a read-only authenticated workspace", async () => {
  const page = await read("../src/app/refunds/page.tsx");
  assert.match(page, /OperatorSessionGate/);
  assert.match(page, /READ ONLY/);
  assert.match(page, /Posted refund history/);
  assert.match(page, /getPaymentRefunds\(/);
  assert.match(page, /refund\.journal_entry_id/);
  assert.match(page, /latest 100 records are shown/);
  assert.doesNotMatch(page, /recordManualRefund|createRefundApprovalRequest|decideRefundApprovalRequest|method:\s*["\x27](POST|DELETE)/);
});

test("refund ledger documentation separates posted refunds from approval requests", async () => {
  const doc = await read(new URL("../../docs/FRONTEND_OPERATOR_REFUND_LEDGER_V1.md", import.meta.url).pathname);
  assert.match(doc, /Read-only/);
  assert.match(doc, /Refund approvals/);
  assert.match(doc, /billing:read/);
});
