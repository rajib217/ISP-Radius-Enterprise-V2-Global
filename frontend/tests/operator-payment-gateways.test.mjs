import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("payment gateway inventory uses the tenant-scoped metadata endpoint", async () => {
  const api = await read("../src/lib/operator-api.ts");
  assert.match(api, /export type PaymentGatewayAccount =/);
  assert.match(api, /getPaymentGatewayAccounts\(/);
  assert.match(api, /\/operator\/payment-gateway-accounts\?/);
  assert.match(api, /cache: "no-store"/);
});

test("payment gateway inventory is read-only and does not expose credential material", async () => {
  const page = await read("../src/app/payment-gateways/page.tsx");
  assert.match(page, /OperatorSessionGate/);
  assert.match(page, /READ ONLY/);
  assert.match(page, /credential_version/);
  assert.match(page, /Secret credentials are never displayed/);
  assert.doesNotMatch(page, /credentials\s*:/);
  assert.doesNotMatch(page, /localStorage|sessionStorage/);
});

test("unknown gateway status is never presented as active", async () => {
  const page = await read("../src/app/payment-gateways/page.tsx");
  assert.match(page, /const known = row\.status === "active" \|\| row\.status === "disabled"/);
  assert.match(page, /"UNKNOWN: " \+ row\.status/);
});
