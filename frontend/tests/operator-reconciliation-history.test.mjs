import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("reconciliation client exposes the tenant-scoped match-event history endpoint", async () => {
  const api = await read("../src/lib/operator-api.ts");
  assert.match(api, /export type ReconciliationMatchEvent =/);
  assert.match(api, /export type ReconciliationMatchEventPage =/);
  assert.match(api, /getReconciliationMatchEvents\(/);
  assert.match(api, /\/operator\/reconciliation\/statements\/\$\{encodeURIComponent\(batchId\)\}\/match-events/);
});

test("reconciliation workspace renders append-only match activity without mutation controls", async () => {
  const page = await read("../src/app/reconciliation/page.tsx");
  assert.match(page, /Matching activity history/);
  assert.match(page, /getReconciliationMatchEvents\(/);
  assert.match(page, /event\.event_type/);
  assert.match(page, /event\.actor_user_id/);
  assert.match(page, /latest 100 events are shown/);
  assert.match(page, /matchEventError/);
  assert.match(page, /OperatorSessionGate/);
  assert.doesNotMatch(page, /autoMatchStatement|unmatchStatementLine|matchStatementLine|reconcileStatementBatch|method:\\s*["\x27](POST|DELETE)/);
});

test("reconciliation match history contract documents the audit and read-only boundary", async () => {
  const doc = await read("../..//docs/FRONTEND_RECONCILIATION_MATCH_HISTORY_V1.md");
  assert.match(doc, /append-only/);
  assert.match(doc, /read-only/);
  assert.match(doc, /100/);
});
