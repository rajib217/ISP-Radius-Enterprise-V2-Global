import { expect, test, type Page } from "@playwright/test";

const operatorSession = {
  operator: {
    user_id: "operator-test-001",
    email: "operator@example.test",
    tenant_id: "tenant-test-001",
    role: "owner",
  },
  permissions: ["sessions:read", "subscribers:read"],
  csrf_token: "operator-csrf-test-token",
};

async function mockOperatorDashboard(page: Page) {
  await page.route("**/operator/session", (route) =>
    route.fulfill({ json: operatorSession }),
  );
  await page.route("**/operator/subscribers?*", (route) =>
    route.fulfill({ json: { items: [], total: 0, limit: 1, offset: 0, has_more: false } }),
  );
  await page.route("**/operator/monitoring/sessions/summary", (route) =>
    route.fulfill({ json: { total_sessions: 0, online: 0, stale: 0, offline: 0, input_octets: 0, output_octets: 0 } }),
  );
}

test("operator password login verifies the server session before opening the console", async ({ page }) => {
  await mockOperatorDashboard(page);
  let loginPayload: Record<string, string> = {};
  await page.route("**/operator/login", async (route) => {
    loginPayload = route.request().postDataJSON() as Record<string, string>;
    await route.fulfill({ status: 204, body: "" });
  });

  await page.goto("/login");
  await page.getByLabel("Work email").fill("operator@example.test");
  await page.getByLabel("Password").fill("test-only-password");
  await page.getByRole("button", { name: /sign in securely/i }).click();

  await expect(page).toHaveURL(/\/$/);
  expect(loginPayload.email).toBe("operator@example.test");
  expect(loginPayload.password).toBe("test-only-password");
});

test("operator TOTP challenge completes before the session is opened", async ({ page }) => {
  await mockOperatorDashboard(page);
  let verificationPayload: Record<string, string> = {};
  await page.route("**/operator/login", (route) =>
    route.fulfill({
      json: {
        mfa_required: true,
        method: "totp",
        challenge: "one-time-login-challenge",
      },
    }),
  );
  await page.route("**/operator/login/totp/verify", async (route) => {
    verificationPayload = route.request().postDataJSON() as Record<string, string>;
    await route.fulfill({ status: 204, body: "" });
  });

  await page.goto("/login");
  await page.getByLabel("Work email").fill("operator@example.test");
  await page.getByLabel("Password").fill("test-only-password");
  await page.getByRole("button", { name: /sign in securely/i }).click();
  await expect(page.getByLabel("Authenticator code")).toBeVisible();
  await page.getByLabel("Authenticator code").fill("123456");
  await page.getByRole("button", { name: /verify and continue/i }).click();

  await expect(page).toHaveURL(/\/$/);
  expect(verificationPayload).toEqual({
    challenge: "one-time-login-challenge",
    code: "123456",
  });
});

test("operator logout sends the session-bound CSRF token and returns to sign in", async ({ page }) => {
  await mockOperatorDashboard(page);
  let csrfHeader = "";
  await page.route("**/operator/logout", async (route) => {
    csrfHeader = route.request().headers()["x-csrf-token"] || "";
    await route.fulfill({ status: 204, body: "" });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Operator account menu" }).click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();

  await expect(page).toHaveURL(/\/login$/);
  expect(csrfHeader).toBe("operator-csrf-test-token");
});

test("operator console remains blocked when session verification is unavailable", async ({ page }) => {
  await page.route("**/operator/session", (route) =>
    route.fulfill({ status: 503, json: { detail: "Unavailable" } }),
  );

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Unable to verify your session" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Operational metrics" })).toHaveCount(0);
});

test("operator login rate-limit errors show a safe message without backend detail", async ({ page }) => {
  await page.route("**/operator/login", (route) =>
    route.fulfill({ status: 429, json: { detail: "internal database exception with sensitive details" } }),
  );

  await page.goto("/login");
  await page.getByLabel("Work email").fill("operator@example.test");
  await page.getByLabel("Password").fill("test-only-password");
  await page.getByRole("button", { name: /sign in securely/i }).click();

  await expect(page.locator('[data-slot="alert-root"]')).toContainText("Too many attempts. Please wait before trying again.");
  await expect(page.locator('[data-slot="alert-root"]')).not.toContainText("internal database exception");
  await expect(page).toHaveURL(/\/login$/);
});
