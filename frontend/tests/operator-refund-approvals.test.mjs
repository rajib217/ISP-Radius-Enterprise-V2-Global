import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("refund approval queue uses tenant-scoped read-only API", async () => {
  const api = await read("../src/lib/operator-api.ts");
  assert.match(api, /export type RefundApprovalRequest =/);
  assert.match(api, /getRefundApprovalRequests\(/);
  assert.match(api, /\/operator\/refund-approval-requests\?/);
  assert.match(api, /cache: "no-store"/);
});

test("refund approval queue exposes no decision or refund mutation actions", async () => {
  const page = await read("../src/app/refund-approvals/page.tsx");
  assert.match(page, /OperatorSessionGate/);
  assert.match(page, /READ ONLY/);
  assert.match(page, /approve and reject actions are intentionally not exposed/i);
  assert.match(page, /An approved request is not recorded money movement/i);
  assert.doesNotMatch(page, /\/decision|refunds\/manual|localStorage|sessionStorage/);
});

test("refund approval queue supports all documented status filters and bounded pages", async () => {
  const page = await read("../src/app/refund-approvals/page.tsx");
  for (const status of ["pending", "approved", "rejected", "expired", "recorded", "all"]) {
    assert.match(page, new RegExp(`value="${status}"`));
  }
  assert.match(page, /pageSize = 50/);
  assert.match(page, /offset \+ pageSize >= total/);
});
