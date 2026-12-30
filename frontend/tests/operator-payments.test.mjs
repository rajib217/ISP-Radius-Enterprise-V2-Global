import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("payment ledger uses the tenant-scoped read-only payment endpoint", async () => {
  const api = await read("../src/lib/operator-api.ts");
  assert.match(api, /export type OperatorPayment =/);
  assert.match(api, /getOperatorPayments\(/);
  assert.match(api, /\/operator\/payments\?/);
  assert.match(api, /cache: "no-store"/);
});

test("payment ledger preserves server monetary values and read-only boundaries", async () => {
  const page = await read("../src/app/payments/page.tsx");
  assert.match(page, /OperatorSessionGate/);
  assert.match(page, /READ ONLY/);
  assert.match(page, /formatMoney\(row.amount, row.currency\)/);
  assert.match(page, /does not create, allocate, refund or reverse payments/);
  assert.doesNotMatch(page, /localStorage|sessionStorage|POST|DELETE/);
});

test("payment channel filters and pagination are bounded by the API page size", async () => {
  const page = await read("../src/app/payments/page.tsx");
  assert.match(page, /pageSize = 50/);
  assert.match(page, /value="bank_transfer"/);
  assert.match(page, /value="mobile_financial_service"/);
  assert.match(page, /offset \+ pageSize >= total/);
});
