import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("subscriber directory exposes a manual refresh action disabled during loading", async () => {
  const page = await read("../src/app/subscribers/page.tsx");
  assert.match(page, /onPress=\{\(\) => void load\(\)\}/);
  assert.match(page, /isDisabled=\{loading\}/);
  assert.match(page, /Refreshing…/);
  assert.match(page, /getSubscriberDirectory/);
});

test("subscriber detail refresh reloads tenant-scoped profile, contact and billing data", async () => {
  const page = await read("../src/app/subscribers/[subscriberId]/page.tsx");
  assert.match(page, /onPress=\{\(\) => void load\(\)\}/);
  assert.match(page, /isDisabled=\{loading\}/);
  assert.match(page, /getSubscriberDetail\(subscriberId/);
  assert.match(page, /getSubscriberContactProfile\(subscriberId/);
  assert.match(page, /getSubscriberBillingHistory\(subscriberId/);
});

test("subscriber pages keep the read-only boundary and backend-scoped API calls", async () => {
  const directory = await read("../src/app/subscribers/page.tsx");
  const detail = await read("../src/app/subscribers/[subscriberId]/page.tsx");
  assert.match(directory, /READ ONLY/);
  assert.match(detail, /READ ONLY/);
  assert.match(directory, /OperatorSessionGate/);
  assert.match(detail, /OperatorSessionGate/);
});
