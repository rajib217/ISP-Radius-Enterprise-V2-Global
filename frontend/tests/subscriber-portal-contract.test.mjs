import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");
const api = await read("../src/lib/subscriber-portal-api.ts");

test("subscriber portal requests are isolated from browser cache and include the session cookie", () => {
  assert.match(api, /credentials:\s*"include"/);
  assert.match(api, /cache:\s*"no-store"/);
});

test("subscriber portal logout sends the readable CSRF cookie as a request header", () => {
  assert.match(api, /subscriber_portal_csrf=/);
  assert.match(api, /"X-CSRF-Token":\s*csrfCookie\(\)/);
  assert.match(api, /"\/subscriber-portal\/logout"/);
});

test("subscriber portal API exposes the expected identity and document endpoints", () => {
  for (const endpoint of [
    "/subscriber-portal/login/challenge",
    "/subscriber-portal/login/verify",
    "/subscriber-portal/session",
    "/subscriber-portal/invoices?limit=",
    "/subscriber-portal/receipts?limit=",
  ]) {
    assert.ok(api.includes(endpoint), `Missing API endpoint: ${endpoint}`);
  }
  assert.match(api, /getPortalInvoice/);
  assert.match(api, /getPortalReceipt/);
});

test("subscriber portal document routes encode identifiers before requesting details and PDFs", async () => {
  const invoice = await read("../src/app/portal/invoices/[invoiceId]/page.tsx");
  const receipt = await read("../src/app/portal/receipts/[receiptId]/page.tsx");
  assert.match(invoice, /getPortalInvoice\(params\.invoiceId\)/);
  assert.match(invoice, /encodeURIComponent\(invoice\.id\)/);
  assert.match(receipt, /getPortalReceipt\(params\.receiptId\)/);
  assert.match(receipt, /encodeURIComponent\(receipt\.id\)/);
});

test("subscriber portal list pages expose pagination and detail navigation", async () => {
  const invoices = await read("../src/app/portal/invoices/page.tsx");
  const receipts = await read("../src/app/portal/receipts/page.tsx");
  assert.match(invoices, /setOffset\(\(value\) => value \+ 10\)/);
  assert.match(invoices, /\/portal\/invoices\/\$\{encodeURIComponent\(item\.id\)\}/);
  assert.match(receipts, /setOffset\(\(value\) => value \+ 10\)/);
  assert.match(receipts, /\/portal\/receipts\/\$\{encodeURIComponent\(item\.id\)\}/);
});


test("subscriber portal list requests forward abort signals and preserve cancellation", () => {
  assert.match(api, /signal\?: AbortSignal/);
  assert.ok(api.includes('"/subscriber-portal/invoices?limit=" + limit + "&offset=" + offset,\n    { signal },'));
  assert.ok(api.includes('"/subscriber-portal/receipts?limit=" + limit + "&offset=" + offset,\n    { signal },'));
  assert.match(api, /reason instanceof DOMException && reason\.name === "AbortError"\) throw reason/);
  assert.match(api, /getPortalSession\(signal\?: AbortSignal\)/);
});
