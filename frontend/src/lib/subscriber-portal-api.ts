export type PortalInvoice = {
  id: string;
  invoice_number?: string;
  status?: string;
  currency?: string;
  issue_date?: string | null;
  due_date?: string | null;
  total?: string | number;
  issued_at?: string | null;
};

export type PortalReceipt = {
  id: string;
  receipt_number?: string;
  status?: string;
  currency?: string;
  amount?: string | number;
  issued_at?: string | null;
};

export class SubscriberPortalError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
    this.name = "SubscriberPortalError";
  }
}

async function portalRequest<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/json", ...(init.body ? { "Content-Type": "application/json" } : {}), ...init.headers },
    });
  } catch (reason) {
    if (reason instanceof DOMException && reason.name === "AbortError") throw reason;
    throw new SubscriberPortalError(0, "Unable to reach the subscriber portal. Check your connection and try again.");
  }
  if (!response.ok) {
    const message = response.status === 401 ? "Your sign-in session has expired."
      : response.status === 403 ? "This request could not be authorized."
      : response.status === 404 ? "The requested document was not found."
      : response.status === 429 ? "Too many attempts. Please wait before trying again."
      : "The portal is temporarily unavailable. Please try again.";
    throw new SubscriberPortalError(response.status, message);
  }
  if (response.status === 204) return undefined as T;
  return response.json() as Promise<T>;
}

export function requestPortalCode(tenant_slug: string, username: string) {
  return portalRequest<{ status: string; challenge_id: string; message: string }>(
    "/subscriber-portal/login/challenge",
    { method: "POST", body: JSON.stringify({ tenant_slug, username }) },
  );
}

export function verifyPortalCode(challenge_id: string, code: string) {
  return portalRequest<{ status: string; expires_at: string }>(
    "/subscriber-portal/login/verify",
    { method: "POST", body: JSON.stringify({ challenge_id, code }) },
  );
}

export function getPortalSession(signal?: AbortSignal) {
  return portalRequest<{ authenticated: boolean }>("/subscriber-portal/session", { signal });
}

function csrfCookie(): string {
  if (typeof document === "undefined") return "";
  const entry = document.cookie.split("; ").find((item) => item.startsWith("subscriber_portal_csrf="));
  return entry ? decodeURIComponent(entry.split("=").slice(1).join("=")) : "";
}

export function logoutPortal() {
  return portalRequest<void>("/subscriber-portal/logout", {
    method: "POST",
    headers: { "X-CSRF-Token": csrfCookie() },
  });
}

export function listPortalInvoices(limit = 10, offset = 0, signal?: AbortSignal) {
  return portalRequest<{ items: PortalInvoice[]; total: number; limit: number; offset: number }>(
    "/subscriber-portal/invoices?limit=" + limit + "&offset=" + offset,
    { signal },
  );
}

export function listPortalReceipts(limit = 10, offset = 0, signal?: AbortSignal) {
  return portalRequest<{ items: PortalReceipt[]; total: number; limit: number; offset: number }>(
    "/subscriber-portal/receipts?limit=" + limit + "&offset=" + offset,
    { signal },
  );
}


export type PortalInvoiceLine = {
  id: string;
  line_number?: number;
  description?: string;
  plan_name?: string | null;
  quantity?: string | number;
  unit_price?: string | number;
  discount_amount?: string | number;
  tax_amount?: string | number;
  line_total?: string | number;
  currency?: string;
};

export type PortalInvoiceDetail = PortalInvoice & {
  customer_name?: string | null;
  customer_username?: string | null;
  service_period_start?: string | null;
  service_period_end?: string | null;
  subtotal?: string | number;
  discount_total?: string | number;
  tax_total?: string | number;
  void_reason?: string | null;
  lines: PortalInvoiceLine[];
};

export type PortalReceiptDetail = PortalReceipt & {
  source_type?: string;
  channel?: string | null;
  provider?: string | null;
  source_reference?: string | null;
  external_transaction_id?: string | null;
  source_reason?: string | null;
  subscriber_name_snapshot?: string | null;
  payer_name_snapshot?: string | null;
  source_occurred_at?: string | null;
};

export function getPortalInvoice(invoiceId: string) {
  return portalRequest<PortalInvoiceDetail>(
    "/subscriber-portal/invoices/" + encodeURIComponent(invoiceId),
  );
}

export function getPortalReceipt(receiptId: string) {
  return portalRequest<PortalReceiptDetail>(
    "/subscriber-portal/receipts/" + encodeURIComponent(receiptId),
  );
}
