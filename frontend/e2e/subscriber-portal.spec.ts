import { expect, test, type Page } from "@playwright/test";

const invoice = {
  id: "inv-test-001",
  invoice_number: "INV-TEST-001",
  status: "issued",
  currency: "BDT",
  issue_date: "2026-12-01",
  due_date: "2026-12-10",
  total: "1250.00",
  subtotal: "1200.00",
  discount_total: "0.00",
  tax_total: "50.00",
  customer_name: "Test Subscriber",
  customer_username: "subscriber-001",
  service_period_start: "2026-12-01",
  service_period_end: "2026-12-31",
  lines: [{
    id: "line-001",
    description: "Monthly broadband service",
    quantity: "1",
    unit_price: "1200.00",
    tax_amount: "50.00",
    line_total: "1250.00",
    currency: "BDT",
  }],
};

const receipt = {
  id: "receipt-test-001",
  receipt_number: "RCT-TEST-001",
  status: "recorded",
  currency: "BDT",
  amount: "1250.00",
  issued_at: "2026-12-02T10:00:00Z",
  source_type: "payment",
  channel: "mobile_banking",
  provider: "TestPay",
  source_reference: "PAY-REF-001",
  external_transaction_id: "TX-001",
  payer_name_snapshot: "Test Subscriber",
};

async function mockDashboard(page: Page) {
  await page.route("**/subscriber-portal/session", (route) =>
    route.fulfill({ json: { authenticated: true } }),
  );
  await page.route("**/subscriber-portal/invoices*", (route) => {
    if (new URL(route.request().url()).pathname.endsWith("/pdf")) {
      return route.fulfill({ status: 200, contentType: "application/pdf", body: "%PDF-test" });
    }
    return route.fulfill({ json: { items: [invoice], total: 1, limit: 10, offset: 0 } });
  });
  await page.route("**/subscriber-portal/receipts*", (route) => {
    if (new URL(route.request().url()).pathname.endsWith("/pdf")) {
      return route.fulfill({ status: 200, contentType: "application/pdf", body: "%PDF-test" });
    }
    return route.fulfill({ json: { items: [receipt], total: 1, limit: 10, offset: 0 } });
  });
}

test("subscriber signs in with an OTP and reaches the private portal dashboard", async ({ page }) => {
  await mockDashboard(page);
  await page.route("**/subscriber-portal/login/challenge", (route) =>
    route.fulfill({ json: { status: "accepted", challenge_id: "challenge-test", message: "If the account is eligible, a code will be sent." } }),
  );
  await page.route("**/subscriber-portal/login/verify", (route) =>
    route.fulfill({ json: { status: "verified", expires_at: "2026-12-25T13:00:00Z" } }),
  );

  await page.goto("/portal/login");
  await page.getByLabel("Provider workspace").fill("test-provider");
  await page.getByLabel("Subscriber username").fill("subscriber-001");
  await page.getByRole("button", { name: /continue with one-time code/i }).click();
  await expect(page.getByRole("heading", { name: "Check your inbox" })).toBeVisible();
  await page.getByLabel("One-time verification code").fill("123456");
  await page.getByRole("button", { name: /verify and sign in/i }).click();

  await expect(page).toHaveURL(/\/portal$/);
  await expect(page.getByRole("heading", { name: "Your service at a glance" })).toBeVisible();
  await expect(page.getByText("INV-TEST-001")).toBeVisible();
  await expect(page.getByText("RCT-TEST-001")).toBeVisible();
});

test("invoice list opens a subscriber-scoped invoice detail and exposes its PDF route", async ({ page }) => {
  await mockDashboard(page);
  await page.route("**/subscriber-portal/invoices/inv-test-001", (route) =>
    route.fulfill({ json: invoice }),
  );

  await page.goto("/portal/invoices");
  await page.getByRole("link", { name: "INV-TEST-001" }).click();

  await expect(page).toHaveURL(/\/portal\/invoices\/inv-test-001$/);
  await expect(page.getByText("Monthly broadband service")).toBeVisible();
  await expect(page.getByText("Test Subscriber")).toBeVisible();
  await expect(page.getByRole("link", { name: /download pdf/i })).toHaveAttribute(
    "href",
    "/subscriber-portal/invoices/inv-test-001/pdf",
  );
});

test("receipt detail displays payment metadata and its PDF route", async ({ page }) => {
  await page.route("**/subscriber-portal/receipts/receipt-test-001", (route) =>
    route.fulfill({ json: receipt }),
  );

  await page.goto("/portal/receipts/receipt-test-001");
  await expect(page.getByRole("heading", { name: "RCT-TEST-001" })).toBeVisible();
  await expect(page.getByText("TestPay")).toBeVisible();
  await expect(page.getByText("TX-001")).toBeVisible();
  await expect(page.getByRole("link", { name: /download pdf/i })).toHaveAttribute(
    "href",
    "/subscriber-portal/receipts/receipt-test-001/pdf",
  );
});

test("expired subscriber session redirects to the portal sign-in page", async ({ page }) => {
  await page.route("**/subscriber-portal/session", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthenticated" } }),
  );
  await page.route("**/subscriber-portal/invoices*", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthenticated" } }),
  );
  await page.route("**/subscriber-portal/receipts*", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthenticated" } }),
  );

  await page.goto("/portal");
  await expect(page).toHaveURL(/\/portal\/login$/);
  await expect(page.getByRole("heading", { name: "Sign in to your account" })).toBeVisible();
});

test("sign out sends the readable CSRF cookie in the logout request", async ({ page, context }) => {
  await mockDashboard(page);
  await context.addCookies([{
    name: "subscriber_portal_csrf",
    value: "csrf-test-token",
    url: "http://127.0.0.1:3000",
    sameSite: "Lax",
  }]);
  let csrfHeader = "";
  await page.route("**/subscriber-portal/logout", async (route) => {
    csrfHeader = route.request().headers()["x-csrf-token"] || "";
    await route.fulfill({ status: 204, body: "" });
  });

  await page.goto("/portal");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/portal\/login$/);
  expect(csrfHeader).toBe("csrf-test-token");
});

test("OTP verification rate limits show a safe retry message", async ({ page }) => {
  await page.route("**/subscriber-portal/login/challenge", (route) =>
    route.fulfill({ json: { status: "accepted", challenge_id: "challenge-rate-limited", message: "If the account is eligible, a code will be sent." } }),
  );
  await page.route("**/subscriber-portal/login/verify", (route) =>
    route.fulfill({ status: 429, json: { detail: "Rate limit exceeded" } }),
  );

  await page.goto("/portal/login");
  await page.getByLabel("Provider workspace").fill("test-provider");
  await page.getByLabel("Subscriber username").fill("subscriber-001");
  await page.getByRole("button", { name: /continue with one-time code/i }).click();
  await page.getByLabel("One-time verification code").fill("123456");
  await page.getByRole("button", { name: /verify and sign in/i }).click();

  await expect(page.locator("p[role=alert]")).toHaveText("Too many attempts. Please wait before trying again.");
  await expect(page).toHaveURL(/\/portal\/login$/);
});

test("invoice pagination requests the next page and preserves the server total", async ({ page }) => {
  await mockDashboard(page);
  const requestedOffsets: string[] = [];
  await page.route("**/subscriber-portal/invoices?*", async (route) => {
    const url = new URL(route.request().url());
    requestedOffsets.push(url.searchParams.get("offset") || "0");
    const offset = Number(url.searchParams.get("offset") || 0);
    await route.fulfill({
      json: {
        items: offset === 0 ? [invoice] : [{ ...invoice, id: "inv-test-002", invoice_number: "INV-TEST-002" }],
        total: 11,
        limit: 10,
        offset,
      },
    });
  });

  await page.goto("/portal/invoices");
  await expect(page.getByText("Showing 1–10 of 11")).toBeVisible();
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(page.getByText("INV-TEST-002")).toBeVisible();
  await expect(page.getByText("Showing 11–11 of 11")).toBeVisible();
  await expect(page.getByRole("button", { name: "Next", exact: true })).toBeDisabled();
  expect(requestedOffsets.slice(-2)).toEqual(["0", "10"]);
});

test("a document not available to the subscriber shows a non-disclosing not-found message", async ({ page }) => {
  await page.route("**/subscriber-portal/invoices/inv-not-owned", (route) =>
    route.fulfill({ status: 404, json: { detail: "Not found" } }),
  );

  await page.goto("/portal/invoices/inv-not-owned");
  await expect(page.locator("p[role=alert]")).toHaveText("The requested document was not found.");
  await expect(page.getByText(/subscriber|tenant/i)).toHaveCount(0);
});

test("invoice and receipt detail routes redirect when the subscriber session expires", async ({ page }) => {
  await page.route("**/subscriber-portal/invoices/inv-expired", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthenticated" } }),
  );
  await page.route("**/subscriber-portal/receipts/receipt-expired", (route) =>
    route.fulfill({ status: 401, json: { detail: "Unauthenticated" } }),
  );

  await page.goto("/portal/invoices/inv-expired");
  await expect(page).toHaveURL(/\/portal\/login$/);
  await expect(page.getByRole("heading", { name: "Sign in to your account" })).toBeVisible();

  await page.goto("/portal/receipts/receipt-expired");
  await expect(page).toHaveURL(/\/portal\/login$/);
  await expect(page.getByRole("heading", { name: "Sign in to your account" })).toBeVisible();
});

test("OTP challenge confirmation does not reveal whether a subscriber identity exists", async ({ page }) => {
  const submittedIdentities: Array<{ tenant_slug: string; username: string }> = [];
  await page.route("**/subscriber-portal/login/challenge", async (route) => {
    submittedIdentities.push(route.request().postDataJSON() as { tenant_slug: string; username: string });
    await route.fulfill({
      status: 202,
      json: {
        status: "accepted",
        challenge_id: "challenge-generic",
        message: "If the account is eligible, a code will be sent.",
      },
    });
  });

  for (const username of ["known-subscriber", "unknown-subscriber"]) {
    await page.goto("/portal/login");
    await page.getByLabel("Provider workspace").fill("test-provider");
    await page.getByLabel("Subscriber username").fill(username);
    await page.getByRole("button", { name: /continue with one-time code/i }).click();
    await expect(page.getByRole("heading", { name: "Check your inbox" })).toBeVisible();
    await expect(page.getByText("Enter the one-time code sent to your verified contact. The code expires after five minutes.")).toBeVisible();
  }

  expect(submittedIdentities.map((identity) => identity.username)).toEqual([
    "known-subscriber",
    "unknown-subscriber",
  ]);
  expect(submittedIdentities.every((identity) => identity.tenant_slug === "test-provider")).toBe(true);
});

test("invoice detail shows a generic authorization error without exposing ownership details", async ({ page }) => {
  await page.route("**/subscriber-portal/invoices/inv-forbidden", (route) =>
    route.fulfill({ status: 403, json: { detail: "Forbidden" } }),
  );

  await page.goto("/portal/invoices/inv-forbidden");
  await expect(page.locator("p[role=alert]")).toHaveText("This request could not be authorized.");
  await expect(page.getByText(/tenant|subscriber id|owner/i)).toHaveCount(0);
});

test("a rejected logout keeps the subscriber on the portal and shows a safe error", async ({ page }) => {
  await mockDashboard(page);
  await page.route("**/subscriber-portal/logout", (route) =>
    route.fulfill({ status: 403, json: { detail: "CSRF validation failed" } }),
  );

  await page.goto("/portal");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.locator("p[role=alert]")).toHaveText("This request could not be authorized.");
  await expect(page).toHaveURL(/\/portal$/);
  await expect(page.getByRole("button", { name: "Sign out" })).toBeEnabled();
});

test("dashboard keeps receipts available when invoice loading fails and can retry", async ({ page }) => {
  await mockDashboard(page);
  let invoiceAttempts = 0;
  await page.route("**/subscriber-portal/invoices?*", async (route) => {
    invoiceAttempts += 1;
    if (invoiceAttempts === 1) {
      return route.fulfill({ status: 503, json: { detail: "Internal failure" } });
    }
    return route.fulfill({ json: { items: [invoice], total: 1, limit: 10, offset: 0 } });
  });

  await page.goto("/portal");
  await expect(page.getByRole("heading", { name: "Your service at a glance" })).toBeVisible();
  await expect(page.getByText("The portal is temporarily unavailable. Please try again.")).toBeVisible();
  await expect(page.getByText("RCT-TEST-001")).toBeVisible();
  await expect(page.getByText("INV-TEST-001")).toHaveCount(0);

  await page.getByRole("button", { name: "Refresh" }).click();
  await expect(page.getByText("INV-TEST-001")).toBeVisible();
  await expect(page.getByText("RCT-TEST-001")).toBeVisible();
  expect(invoiceAttempts).toBe(2);
});

