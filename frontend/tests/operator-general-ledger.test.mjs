import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("general ledger API client uses tenant-scoped accounting endpoints", async () => {
  const api = await read("../src/lib/operator-api.ts");
  assert.match(api, /export type TrialBalanceReport/);
  assert.match(api, /export type GeneralLedgerReport/);
  assert.match(api, /getTrialBalance\(/);
  assert.match(api, /getGeneralLedger\(/);
  assert.match(api, /\/operator\/reports\/accounting\/accounts\/\$\{encodeURIComponent\(accountId\)\}\/ledger/);
  assert.match(api, /downloadGeneralLedgerPdf/);
  assert.match(api, /downloadGeneralLedgerCsv/);
  assert.match(api, /downloadGeneralLedgerXlsx/);
  assert.match(api, /getJournalEntry\(/);
});

test("general ledger workspace is read-only and exposes server balances and exports", async () => {
  const page = await read("../src/app/general-ledger/page.tsx");
  assert.match(page, /OperatorSessionGate/);
  assert.match(page, /Opening balance/);
  assert.match(page, /Closing balance/);
  assert.match(page, /running_balance/);
  assert.match(page, /exportReport\("PDF"\)/);
  assert.match(page, /exportReport\("CSV"\)/);
  assert.match(page, /exportReport\("XLSX"\)/);
  assert.match(page, /journal_entry_id/);
  assert.doesNotMatch(page, /method:\s*["\x27](POST|PUT|PATCH|DELETE)/);
});

test("journal detail shows immutable double-entry lines without mutation controls", async () => {
  const page = await read("../src/app/ledger/journals/[journalId]/page.tsx");
  assert.match(page, /OperatorSessionGate/);
  assert.match(page, /getJournalEntry/);
  assert.match(page, /Total debits/);
  assert.match(page, /Total credits/);
  assert.match(page, /Journal lines/);
  assert.match(page, /reversal_of/);
  assert.doesNotMatch(page, /method:\s*["\x27](POST|PUT|PATCH|DELETE)/);
});

test("general ledger documentation records permission, tenant and export boundaries", async () => {
  const doc = await read("../../docs/FRONTEND_OPERATOR_GENERAL_LEDGER_V1.md");
  assert.match(doc, /billing:read/);
  assert.match(doc, /tenant isolation/);
  assert.match(doc, /500-line export cap/);
  assert.match(doc, /Read-only/);
});
