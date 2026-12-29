import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("operator login and MFA requests keep credentials in secure same-origin fetches", async () => {
  const login = await read("../src/app/login/login-form.tsx");
  assert.match(login, /credentials:\s*"include"/);
  assert.match(login, /cache:\s*"no-store"/);
  for (const endpoint of [
    '"/operator/login"',
    '"/operator/login/totp/verify"',
    '"/operator/login/recovery/verify"',
    '"/operator/login/webauthn/verify"',
  ]) {
    assert.ok(login.includes(endpoint), `Missing operator authentication endpoint: ${endpoint}`);
  }
  assert.match(login, /if \(response\.status === 409/);
  assert.match(login, /finishLogin\(\)/);
  assert.doesNotMatch(login, /localStorage|sessionStorage/);
});

test("operator session gate fails closed and redirects only on an unauthenticated response", async () => {
  const gate = await read("../src/components/operator-session-gate.tsx");
  assert.match(gate, /credentials:\s*"include"/);
  assert.match(gate, /cache:\s*"no-store"/);
  assert.match(gate, /response\.status === 401/);
  assert.match(gate, /setState\("unavailable"\)/);
  assert.match(gate, /Access remains blocked/);
});

test("operator logout submits backend-issued CSRF material and waits for revocation", async () => {
  const menu = await read("../src/components/operator-account-menu.tsx");
  assert.match(menu, /csrf_token:\s*string/);
  assert.match(menu, /"X-CSRF-Token":\s*session\.csrf_token/);
  assert.match(menu, /response\.status !== 204/);
  assert.match(menu, /Your session may still be active/);
  assert.match(menu, /router\.replace\("\/login"\)/);
});

test("operator session and account UI never persist authentication material in browser storage", async () => {
  const sources = await Promise.all([
    read("../src/components/operator-session-gate.tsx"),
    read("../src/components/operator-account-menu.tsx"),
    read("../src/app/login/login-form.tsx"),
  ]);
  for (const source of sources) {
    assert.doesNotMatch(source, /localStorage|sessionStorage/);
  }
});

test("operator login errors are mapped to safe messages instead of rendering backend detail text", async () => {
  const login = await read("../src/app/login/login-form.tsx");
  assert.match(login, /case 401:[\s\S]*The sign-in details or verification code were not accepted/);
  assert.match(login, /case 429:[\s\S]*Too many attempts/);
  assert.match(login, /case 503:[\s\S]*authentication service is temporarily unavailable/);
  assert.doesNotMatch(login, /body\.detail/);
});
