export type OperatorSessionState = "online" | "stale" | "offline";

export type SubscriberSession = {
  id: string;
  nas_identifier: string;
  session_id: string;
  username: string;
  status: "active" | "stopped";
  started_at: string | null;
  last_event_at: string;
  stopped_at: string | null;
  input_octets: number | null;
  output_octets: number | null;
  session_seconds: number | null;
  terminate_cause: string | null;
  state: OperatorSessionState;
  duration_seconds: number;
};

export type SessionPage = {
  items: SubscriberSession[];
  limit: number;
  offset: number;
};

export type SessionSummary = {
  total_sessions: number;
  online: number;
  stale: number;
  offline: number;
  input_octets: number;
  output_octets: number;
};

export class OperatorApiError extends Error {
  readonly status: number;
  readonly retryAfter: string | null;

  constructor(status: number, message: string, retryAfter: string | null = null) {
    super(message);
    this.name = "OperatorApiError";
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

async function operatorGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/json" },
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new OperatorApiError(0, "The operator API could not be reached.");
  }

  if (!response.ok) {
    const safeMessage =
      response.status === 401 ? "Your operator session has expired."
      : response.status === 403 ? "Your account does not have permission to view this information."
      : response.status === 429 ? "Too many requests. Wait before refreshing."
      : response.status === 503 ? "The operator service is temporarily unavailable."
      : "The operator API could not load this information.";
    throw new OperatorApiError(response.status, safeMessage, response.headers.get("Retry-After"));
  }
  return response.json() as Promise<T>;
}

export function getSessionPage(
  filters: {
    state?: OperatorSessionState | "all";
    search?: string;
    nasIdentifier?: string;
    limit: number;
    offset: number;
  },
  signal?: AbortSignal,
): Promise<SessionPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit),
    offset: String(filters.offset),
  });
  if (filters.state && filters.state !== "all") params.set("state", filters.state);
  if (filters.search?.trim()) params.set("search", filters.search.trim());
  if (filters.nasIdentifier?.trim()) params.set("nas_identifier", filters.nasIdentifier.trim());
  return operatorGet<SessionPage>(`/operator/monitoring/sessions?${params.toString()}`, signal);
}

export function getSessionSummary(signal?: AbortSignal): Promise<SessionSummary> {
  return operatorGet<SessionSummary>("/operator/monitoring/sessions/summary", signal);
}


export type SubscriberStatus = "pending" | "active" | "suspended" | "terminated";

export type SubscriberDirectoryItem = {
  id: string;
  username: string;
  full_name: string;
  status: SubscriberStatus;
  service_plan_id: string;
  plan_code: string;
  plan_name: string;
  plan_price: string | number;
  currency: string;
  billing_period_days: number;
  download_bps: number;
  upload_bps: number;
  created_at: string;
};

export type SubscriberDirectoryPage = {
  items: SubscriberDirectoryItem[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
};

export type SubscriberAuditEvent = {
  id: string;
  action: string;
  actor_kind: "operator" | "system";
  actor_email: string | null;
  created_at: string;
  channel: string | null;
  status: string | null;
  contact_version: number | null;
};

export type SubscriberDetail = {
  subscriber: {
    id: string;
    username: string;
    full_name: string;
    status: SubscriberStatus;
    created_at: string;
  };
  service_plan: {
    id: string;
    code: string;
    name: string;
    price: string;
    currency: string;
    billing_period_days: number;
    download_bps: number;
    upload_bps: number;
    enabled: boolean;
  };
  audit_events: SubscriberAuditEvent[];
  audit_limit: number;
  audit_offset: number;
  audit_has_more: boolean;
};

export type SubscriberContactProfile = {
  subscriber_id: string;
  contact_version: number;
  email: string;
  phone: string;
  email_verified: boolean;
  phone_verified: boolean;
  email_verified_at: string | null;
  phone_verified_at: string | null;
  updated_at: string;
};

export function getSubscriberDetail(
  subscriberId: string,
  filters: { eventLimit?: number; eventOffset?: number } = {},
  signal?: AbortSignal,
): Promise<SubscriberDetail> {
  const params = new URLSearchParams({
    event_limit: String(filters.eventLimit ?? 20),
    event_offset: String(filters.eventOffset ?? 0),
  });
  return operatorGet<SubscriberDetail>(
    `/operator/subscribers/${encodeURIComponent(subscriberId)}?${params.toString()}`, signal,
  );
}

export function getSubscriberContactProfile(
  subscriberId: string,
  signal?: AbortSignal,
): Promise<SubscriberContactProfile> {
  return operatorGet<SubscriberContactProfile>(
    `/operator/subscribers/${encodeURIComponent(subscriberId)}/contact-profile`, signal,
  );
}

export type SubscriberBillingEvent = {
  event_type: "invoice" | "credit_note" | "debit_note" | "payment" | "refund" | "allocation" | "allocation_reversal";
  occurred_at: string;
  id: string;
  reference: string;
  status: string;
  amount: string;
  currency: string;
  channel: string | null;
  detail: string | null;
  related_reference: string | null;
  receipt_number: string | null;
};

export type SubscriberBillingHistory = {
  items: SubscriberBillingEvent[];
  total: number;
  limit: number;
  offset: number;
  has_more: boolean;
};

export function getSubscriberBillingHistory(
  subscriberId: string,
  filters: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<SubscriberBillingHistory> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 50),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<SubscriberBillingHistory>(
    `/operator/subscribers/${encodeURIComponent(subscriberId)}/billing-history?${params.toString()}`,
    signal,
  );
}

export function getSubscriberDirectory(
  filters: { status?: SubscriberStatus | "all"; search?: string; limit: number; offset: number },
  signal?: AbortSignal,
): Promise<SubscriberDirectoryPage> {
  const params = new URLSearchParams({ limit: String(filters.limit), offset: String(filters.offset) });
  if (filters.status && filters.status !== "all") params.set("status", filters.status);
  if (filters.search?.trim()) params.set("search", filters.search.trim());
  return operatorGet<SubscriberDirectoryPage>("/operator/subscribers?" + params.toString(), signal);
}

export function formatSpeed(bitsPerSecond: number): string {
  if (!Number.isFinite(bitsPerSecond) || bitsPerSecond <= 0) return "—";
  const mbps = bitsPerSecond / 1_000_000;
  return mbps >= 1000 ? (mbps / 1000).toFixed(2) + " Gbps" : mbps.toLocaleString(undefined, { maximumFractionDigits: 2 }) + " Mbps";
}

export function formatMoney(amount: string | number, currency: string): string {
  const numeric = Number(amount);
  if (!Number.isFinite(numeric)) return "—";
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency, maximumFractionDigits: 2 }).format(numeric);
  } catch {
    return numeric.toFixed(2) + " " + currency;
  }
}

export function formatBytes(value: number): string {
  if (!Number.isFinite(value) || value < 0) return "—";
  if (value < 1024) return `${value} B`;
  const units = ["KB", "MB", "GB", "TB", "PB"];
  let amount = value;
  let unit = -1;
  do {
    amount /= 1024;
    unit += 1;
  } while (amount >= 1024 && unit < units.length - 1);
  return `${amount.toFixed(amount >= 10 ? 1 : 2)} ${units[unit]}`;
}

export function formatDuration(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return days > 0 ? `${days}d ${hours}h` : hours > 0 ? `${hours}h ${minutes}m` : `${minutes}m`;
}

export function formatTimestamp(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}


export type InvoiceLineSnapshot = {
  id: string;
  line_number: number;
  description: string;
  plan_code: string | null;
  plan_name: string | null;
  quantity: string;
  unit_price: string;
  discount_amount: string;
  tax_rate: string;
  tax_amount: string;
  line_total: string;
  currency: string;
};

export type InvoiceDetail = {
  id: string;
  subscriber_id: string;
  invoice_number: string | null;
  status: "draft" | "issued" | "void";
  currency: string;
  customer_name: string;
  customer_username: string;
  issue_date: string | null;
  due_date: string;
  service_period_start: string | null;
  service_period_end: string | null;
  subtotal: string;
  discount_total: string;
  tax_total: string;
  total: string;
  created_at: string;
  issued_at: string | null;
  voided_at: string | null;
  void_reason: string | null;
  lines: InvoiceLineSnapshot[];
};

export function getInvoice(invoiceId: string, signal?: AbortSignal): Promise<InvoiceDetail> {
  return operatorGet<InvoiceDetail>(
    `/operator/invoices/${encodeURIComponent(invoiceId)}`, signal,
  );
}

export async function downloadInvoicePdf(invoiceId: string, signal?: AbortSignal): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(`/operator/invoices/${encodeURIComponent(invoiceId)}/pdf`, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/pdf" },
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new OperatorApiError(0, "The invoice PDF could not be reached.");
  }
  if (!response.ok) {
    const message = response.status === 401
      ? "Your operator session has expired."
      : response.status === 403
        ? "Your account does not have permission to export invoices."
        : response.status === 404
          ? "Invoice not found in the active tenant."
          : response.status === 409
            ? "Only issued or void invoices can be exported."
            : "The invoice PDF could not be generated.";
    throw new OperatorApiError(response.status, message, response.headers.get("Retry-After"));
  }
  return response.blob();
}


export type ReceiptDetail = {
  id: string;
  receipt_number: string;
  source_type: "payment" | "refund";
  payment_id: string;
  refund_id: string | null;
  subscriber_id: string;
  amount: string;
  currency: string;
  channel: string | null;
  provider: string | null;
  external_transaction_id: string | null;
  source_reference: string | null;
  source_reason: string | null;
  subscriber_name_snapshot: string;
  subscriber_username_snapshot: string;
  payer_name_snapshot: string | null;
  source_occurred_at: string | null;
  issued_at: string;
  issued_by: string;
  journal_entry_id: string;
  created_at: string;
};

export function getPaymentReceipt(paymentId: string, signal?: AbortSignal): Promise<ReceiptDetail> {
  return operatorGet<ReceiptDetail>(
    `/operator/payments/${encodeURIComponent(paymentId)}/receipt`, signal,
  );
}

export function getRefundReceipt(refundId: string, signal?: AbortSignal): Promise<ReceiptDetail> {
  return operatorGet<ReceiptDetail>(
    `/operator/refunds/${encodeURIComponent(refundId)}/receipt`, signal,
  );
}

export async function downloadReceiptPdf(receiptId: string, signal?: AbortSignal): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(`/operator/receipts/${encodeURIComponent(receiptId)}/pdf`, {
      method: "GET",
      credentials: "include",
      cache: "no-store",
      headers: { Accept: "application/pdf" },
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new OperatorApiError(0, "The receipt PDF could not be reached.");
  }
  if (!response.ok) {
    const message = response.status === 401
      ? "Your operator session has expired."
      : response.status === 403
        ? "Your account does not have permission to export receipts."
        : response.status === 404
          ? "Receipt not found in the active tenant."
          : "The receipt PDF could not be generated.";
    throw new OperatorApiError(response.status, message, response.headers.get("Retry-After"));
  }
  return response.blob();
}


export type PaymentGatewayAccount = {
  provider: string;
  account_key: string;
  credential_version: number | null;
  status: string;
  created_at: string;
  updated_at: string;
};

export type PaymentGatewayAccountPage = {
  items: PaymentGatewayAccount[];
  limit: number;
  offset: number;
};

export function getPaymentGatewayAccounts(
  filters: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<PaymentGatewayAccountPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 100),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<PaymentGatewayAccountPage>(
    `/operator/payment-gateway-accounts?${params.toString()}`, signal,
  );
}


export type OperatorPayment = {
  id: string;
  subscriber_id: string;
  payment_number: string;
  amount: string;
  currency: string;
  channel: string;
  source_kind: string;
  gateway_account_key: string | null;
  reference: string | null;
  received_at: string | null;
  confirmed_at: string;
};

export type OperatorPaymentPage = {
  items: OperatorPayment[];
  total: number;
  limit: number;
  offset: number;
};

export function getOperatorPayments(
  filters: { channel?: string; limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<OperatorPaymentPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 50),
    offset: String(filters.offset ?? 0),
  });
  if (filters.channel && filters.channel !== "all") params.set("channel", filters.channel);
  return operatorGet<OperatorPaymentPage>(`/operator/payments?${params.toString()}`, signal);
}


export type RefundApprovalRequest = {
  id: string;
  payment_id: string;
  requester_user_id: string;
  amount: string;
  currency: string;
  refund_channel: string;
  external_reference: string | null;
  reason: string;
  refunded_at: string;
  status: "pending" | "approved" | "rejected" | "expired" | "recorded" | string;
  requested_at: string;
  expires_at: string;
  approver_user_id: string | null;
  decided_at: string | null;
  decision_reason: string | null;
  recorded_at: string | null;
};

export type RefundApprovalRequestPage = {
  items: RefundApprovalRequest[];
  total: number;
};

export function getRefundApprovalRequests(
  filters: { status?: string; limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<RefundApprovalRequestPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 50),
    offset: String(filters.offset ?? 0),
  });
  if (filters.status && filters.status !== "all") params.set("status", filters.status);
  return operatorGet<RefundApprovalRequestPage>(
    `/operator/refund-approval-requests?${params.toString()}`, signal,
  );
}


export type OperatorInvoiceSummary = {
  id: string;
  subscriber_id: string;
  invoice_number: string | null;
  status: "draft" | "issued" | "void";
  currency: string;
  customer_name: string;
  customer_username: string;
  issue_date: string | null;
  due_date: string;
  subtotal: string;
  discount_total: string;
  tax_total: string;
  total: string;
  created_at: string;
};

export type OperatorInvoicePage = {
  items: OperatorInvoiceSummary[];
  total: number;
  limit: number;
  offset: number;
};

export function getOperatorInvoices(
  filters: { status?: string; limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<OperatorInvoicePage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 50),
    offset: String(filters.offset ?? 0),
  });
  if (filters.status && filters.status !== "all") params.set("status", filters.status);
  return operatorGet<OperatorInvoicePage>(`/operator/invoices?${params.toString()}`, signal);
}

export type InvoiceOutstandingBalance = {
  invoice_id: string;
  currency: string;
  status: "issued";
  invoice_total: string;
  allocated_amount: string;
  credited_amount: string;
  debited_amount: string;
  outstanding_amount: string;
};

export type InvoiceAdjustmentNote = {
  id: string;
  invoice_id: string;
  credit_note_number?: string;
  debit_note_number?: string;
  amount: string;
  currency: string;
  reason: string;
  created_by: string;
  issued_at: string;
  journal_entry_id: string;
  created_at: string;
};

export type InvoiceAdjustmentNotePage = {
  items: InvoiceAdjustmentNote[];
  total: number;
  limit: number;
  offset: number;
};

export function getInvoiceOutstandingBalance(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceOutstandingBalance> {
  return operatorGet<InvoiceOutstandingBalance>(
    `/operator/invoices/${encodeURIComponent(invoiceId)}/balance`, signal,
  );
}

export function getInvoiceCreditNotes(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceAdjustmentNotePage> {
  return operatorGet<InvoiceAdjustmentNotePage>(
    `/operator/invoices/${encodeURIComponent(invoiceId)}/credit-notes?limit=50&offset=0`, signal,
  );
}

export function getInvoiceDebitNotes(
  invoiceId: string,
  signal?: AbortSignal,
): Promise<InvoiceAdjustmentNotePage> {
  return operatorGet<InvoiceAdjustmentNotePage>(
    `/operator/invoices/${encodeURIComponent(invoiceId)}/debit-notes?limit=50&offset=0`, signal,
  );
}


export type TrialBalanceAccount = {
  account_id: string;
  code: string;
  name: string;
  account_type: string;
  currency: string;
  is_active: boolean;
  debit_total: string;
  credit_total: string;
  normal_balance: string;
};

export type TrialBalanceReport = {
  as_of: string;
  timezone: string;
  accounts: TrialBalanceAccount[];
  currency_totals: Array<{ currency: string; debit_total: string; credit_total: string; difference: string }>;
};

export type GeneralLedgerItem = {
  journal_entry_id: string;
  reference: string;
  description: string;
  effective_at: string;
  journal_line_id: string;
  line_number: number;
  side: "debit" | "credit";
  amount: string;
  memo: string | null;
  running_balance: string;
};

export type GeneralLedgerReport = {
  account: { account_id: string; code: string; name: string; account_type: string; currency: string };
  date_from: string;
  date_to: string;
  timezone: string;
  opening_balance: string;
  closing_balance: string;
  items: GeneralLedgerItem[];
  total: number;
  limit: number;
  offset: number;
};

export function getTrialBalance(asOf: string, signal?: AbortSignal): Promise<TrialBalanceReport> {
  const params = new URLSearchParams({ as_of: asOf });
  return operatorGet<TrialBalanceReport>(`/operator/reports/accounting/trial-balance?${params.toString()}`, signal);
}

export function getGeneralLedger(
  accountId: string,
  filters: { dateFrom: string; dateTo: string; limit?: number; offset?: number },
  signal?: AbortSignal,
): Promise<GeneralLedgerReport> {
  const params = new URLSearchParams({
    date_from: filters.dateFrom,
    date_to: filters.dateTo,
    limit: String(filters.limit ?? 100),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<GeneralLedgerReport>(
    `/operator/reports/accounting/accounts/${encodeURIComponent(accountId)}/ledger?${params.toString()}`,
    signal,
  );
}

async function downloadGeneralLedgerFile(
  accountId: string, dateFrom: string, dateTo: string, format: "pdf" | "csv" | "xlsx",
): Promise<Blob> {
  let response: Response;
  try {
    const params = new URLSearchParams({ date_from: dateFrom, date_to: dateTo });
    response = await fetch(
      `/operator/reports/accounting/accounts/${encodeURIComponent(accountId)}/ledger.${format}?${params.toString()}`,
      { credentials: "include", cache: "no-store", headers: { Accept: format === "pdf" ? "application/pdf" : format === "csv" ? "text/csv" : "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" } },
    );
  } catch {
    throw new OperatorApiError(0, "The general ledger export could not be reached.");
  }
  if (!response.ok) {
    const message = response.status === 401 ? "Your operator session has expired."
      : response.status === 403 ? "Your role does not have permission to export general ledger reports."
      : response.status === 404 ? "Account not found in the active tenant."
      : response.status === 422 ? "The report exceeds the 500-line export limit. Narrow the date range."
      : "The general ledger export could not be generated.";
    throw new OperatorApiError(response.status, message, response.headers.get("Retry-After"));
  }
  return response.blob();
}

export const downloadGeneralLedgerPdf = (accountId: string, dateFrom: string, dateTo: string) =>
  downloadGeneralLedgerFile(accountId, dateFrom, dateTo, "pdf");
export const downloadGeneralLedgerCsv = (accountId: string, dateFrom: string, dateTo: string) =>
  downloadGeneralLedgerFile(accountId, dateFrom, dateTo, "csv");
export const downloadGeneralLedgerXlsx = (accountId: string, dateFrom: string, dateTo: string) =>
  downloadGeneralLedgerFile(accountId, dateFrom, dateTo, "xlsx");


export type JournalEntryDetail = {
  journal_id: string;
  reference: string;
  description: string;
  effective_at: string;
  created_at: string;
  status: "posted" | "reversed";
  reversal_of: string | null;
  lines: Array<{
    line_id: string;
    line_number: number;
    side: "debit" | "credit";
    amount: string;
    currency: string;
    memo: string | null;
    account_id: string;
    account_code: string;
    account_name: string;
    account_type: string;
  }>;
  debit_total: string;
  credit_total: string;
  is_balanced: boolean;
};

export function getJournalEntry(journalId: string, signal?: AbortSignal): Promise<JournalEntryDetail> {
  return operatorGet<JournalEntryDetail>(`/operator/ledger/journals/${encodeURIComponent(journalId)}`, signal);
}


export type SubscriberAccountStatementItem = {
  occurred_at: string;
  transaction_type: string;
  reference: string;
  description: string | null;
  currency: string;
  debit_amount: string;
  credit_amount: string;
  running_balance: string;
  source_type: string;
  source_id: string;
};

export type SubscriberAccountStatement = {
  subscriber: { subscriber_id: string; full_name: string; username: string };
  date_from: string;
  date_to: string;
  timezone: string;
  items: SubscriberAccountStatementItem[];
  total: number;
  limit: number;
  offset: number;
  currency_totals: Array<{
    currency: string;
    opening_balance: string;
    period_debits: string;
    period_credits: string;
    closing_balance: string;
    transaction_count: number;
  }>;
};

export function getSubscriberAccountStatement(
  subscriberId: string,
  filters: { dateFrom: string; dateTo: string; limit?: number; offset?: number },
  signal?: AbortSignal,
): Promise<SubscriberAccountStatement> {
  const params = new URLSearchParams({
    date_from: filters.dateFrom,
    date_to: filters.dateTo,
    limit: String(filters.limit ?? 100),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<SubscriberAccountStatement>(
    `/operator/reports/billing/subscribers/${encodeURIComponent(subscriberId)}/account-statement?${params.toString()}`,
    signal,
  );
}

export async function downloadSubscriberAccountStatementPdf(
  subscriberId: string,
  dateFrom: string,
  dateTo: string,
  signal?: AbortSignal,
): Promise<Blob> {
  let response: Response;
  try {
    const params = new URLSearchParams({ date_from: dateFrom, date_to: dateTo });
    response = await fetch(
      `/operator/reports/billing/subscribers/${encodeURIComponent(subscriberId)}/account-statement/pdf?${params.toString()}`,
      { credentials: "include", cache: "no-store", headers: { Accept: "application/pdf" }, signal },
    );
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new OperatorApiError(0, "The account statement PDF could not be reached.");
  }
  if (!response.ok) {
    const message = response.status === 401 ? "Your operator session has expired."
      : response.status === 403 ? "Your role does not have permission to export account statements."
      : response.status === 404 ? "Subscriber not found in the active tenant."
      : response.status === 422 ? "The statement contains more than 500 transactions. Narrow the date range."
      : "The account statement PDF could not be generated.";
    throw new OperatorApiError(response.status, message, response.headers.get("Retry-After"));
  }
  return response.blob();
}


export type ReconciliationBatch = {
  id: string;
  account_id: string;
  source_file_name: string;
  currency: string;
  period_start: string;
  period_end: string;
  line_count: number;
  credit_total: string;
  debit_total: string;
  status: "open" | "reconciled" | string;
  imported_at: string;
  reconciled_at: string | null;
};

export type ReconciliationBatchPage = {
  items: ReconciliationBatch[];
  total: number;
  limit: number;
  offset: number;
};

export type ReconciliationReport = {
  batch: ReconciliationBatch & { file_digest: string; imported_by: string; reconciled_by: string | null };
  summary: {
    line_count: number;
    matched_count: number;
    unmatched_count: number;
    credit_total: string;
    debit_total: string;
    matched_credit_total: string;
    matched_debit_total: string;
    unmatched_credit_total: string;
    unmatched_debit_total: string;
  };
};

export type ReconciliationLine = {
  id: string;
  line_number: number;
  transaction_date: string;
  direction: "credit" | "debit";
  amount: string;
  currency: string;
  reference: string | null;
  external_transaction_id: string | null;
  description: string | null;
  match_id: string | null;
  source_type: "payment" | "refund" | null;
  payment_id: string | null;
  refund_id: string | null;
  match_method: string | null;
  match_reason: string | null;
  match_status: string | null;
};

export type ReconciliationLinePage = {
  items: ReconciliationLine[];
  total: number;
  limit: number;
  offset: number;
};

export function getReconciliationBatches(
  filters: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<ReconciliationBatchPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 50),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<ReconciliationBatchPage>(`/operator/reconciliation/statements?${params.toString()}`, signal);
}

export function getReconciliationReport(batchId: string, signal?: AbortSignal): Promise<ReconciliationReport> {
  return operatorGet<ReconciliationReport>(`/operator/reconciliation/statements/${encodeURIComponent(batchId)}/report`, signal);
}

export function getReconciliationLines(
  batchId: string,
  filters: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<ReconciliationLinePage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 100),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<ReconciliationLinePage>(
    `/operator/reconciliation/statements/${encodeURIComponent(batchId)}/lines?${params.toString()}`, signal,
  );
}


export type ReconciliationMatchEvent = {
  id: string;
  statement_line_id: string;
  match_id: string | null;
  event_type: string;
  source_type: "payment" | "refund" | null;
  payment_id: string | null;
  refund_id: string | null;
  actor_user_id: string | null;
  reason: string | null;
  created_at: string;
};

export type ReconciliationMatchEventPage = {
  items: ReconciliationMatchEvent[];
  total: number;
  limit: number;
  offset: number;
};

export function getReconciliationMatchEvents(
  batchId: string,
  filters: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<ReconciliationMatchEventPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 100),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<ReconciliationMatchEventPage>(
    `/operator/reconciliation/statements/${encodeURIComponent(batchId)}/match-events?${params.toString()}`,
    signal,
  );
}


export type PaymentRefund = {
  id: string;
  amount: string;
  currency: string;
  refund_channel: string;
  external_reference: string | null;
  reason: string;
  refunded_at: string;
  created_by: string;
  journal_entry_id: string;
  created_at: string;
  approval_request_id: string | null;
};

export type PaymentRefundPage = {
  items: PaymentRefund[];
  total: number;
  limit: number;
  offset: number;
};

export function getPaymentRefunds(
  paymentId: string,
  filters: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<PaymentRefundPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 100),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<PaymentRefundPage>(
    `/operator/payments/${encodeURIComponent(paymentId)}/refunds?${params.toString()}`,
    signal,
  );
}


export type PaymentAllocationReversal = {
  id: string;
  amount: string;
  reason: string;
  created_by: string;
  created_at: string;
  journal_entry_id: string;
};

export type PaymentAllocation = {
  id: string;
  payment_id: string;
  invoice_id: string;
  amount: string;
  currency: string;
  reason: string;
  created_by: string;
  created_at: string;
  journal_entry_id: string;
  reversals: PaymentAllocationReversal[];
  reversed_amount: string;
  remaining_amount: string;
};

export type PaymentAllocationPage = {
  items: PaymentAllocation[];
  total: number;
  limit: number;
  offset: number;
};

export type PaymentCreditBalance = {
  payment_id: string;
  currency: string;
  payment_amount: string;
  allocated_amount: string;
  refunded_amount: string;
  available_credit: string;
};

export function getPaymentAllocations(
  paymentId: string,
  filters: { limit?: number; offset?: number } = {},
  signal?: AbortSignal,
): Promise<PaymentAllocationPage> {
  const params = new URLSearchParams({
    limit: String(filters.limit ?? 50),
    offset: String(filters.offset ?? 0),
  });
  return operatorGet<PaymentAllocationPage>(
    `/operator/payments/${encodeURIComponent(paymentId)}/allocations?${params.toString()}`,
    signal,
  );
}

export function getPaymentCreditBalance(
  paymentId: string,
  signal?: AbortSignal,
): Promise<PaymentCreditBalance> {
  return operatorGet<PaymentCreditBalance>(
    `/operator/payments/${encodeURIComponent(paymentId)}/credit-balance`,
    signal,
  );
}
