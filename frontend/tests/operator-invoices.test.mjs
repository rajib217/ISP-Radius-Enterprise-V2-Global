import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("invoice register uses the tenant-scoped read-only invoice list API", async () => {
  const api = await read("../src/lib/operator-api.ts");
  assert.match(api, /export type OperatorInvoiceSummary =/);
  assert.match(api, /getOperatorInvoices\(/);
  assert.match(api, /\/operator\/invoices\?/);
  assert.match(api, /operatorGet<OperatorInvoicePage>/);
});

test("invoice register is session-gated and preserves server monetary values", async () => {
  const page = await read("../src/app/invoices/page.tsx");
  assert.match(page, /OperatorSessionGate/);
  assert.match(page, /READ ONLY/);
  assert.match(page, /formatMoney\(row.total, row.currency\)/);
  assert.match(page, /\/invoices\/" \+ row.id/);
  assert.doesNotMatch(page, /localStorage|sessionStorage|method:\s*["']POST|method:\s*["']DELETE/);
});

test("invoice register supports bounded server pagination and all invoice statuses", async () => {
  const page = await read("../src/app/invoices/page.tsx");
  assert.match(page, /pageSize = 50/);
  assert.match(page, /value="draft"/);
  assert.match(page, /value="issued"/);
  assert.match(page, /value="void"/);
  assert.match(page, /offset \+ pageSize >= total/);
});

test("invoice detail reads server-owned balance and adjustment histories", async () => {
  const api = await read("../src/lib/operator-api.ts");
  const page = await read("../src/app/invoices/[invoiceId]/page.tsx");
  assert.match(api, /getInvoiceOutstandingBalance\(/);
  assert.match(api, /\/operator\/invoices\/\$\{encodeURIComponent\(invoiceId\)\}\/balance/);
  assert.match(api, /getInvoiceCreditNotes\(/);
  assert.match(api, /\/credit-notes\?limit=50&offset=0/);
  assert.match(api, /getInvoiceDebitNotes\(/);
  assert.match(api, /\/debit-notes\?limit=50&offset=0/);
  assert.match(page, /Financial position/);
  assert.match(page, /balance\.outstanding_amount/);
  assert.match(page, /creditNotes\.items\.map/);
  assert.match(page, /debitNotes\.items\.map/);
  assert.match(page, /Promise\.allSettled/);
  assert.doesNotMatch(page, /method:\s*["']POST|method:\s*["']PATCH|method:\s*["']DELETE/);
});
