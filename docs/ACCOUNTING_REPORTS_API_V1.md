# Accounting Reports API v1

Base accounting reports merged to `main` in PR #34. Cash Flow Statement v1 is under review on `feature/cash-flow-statement-v1`.

## Scope

This read-only reporting layer exposes three reports over the tenant's posted double-entry journal history:

- Trial balance as of a tenant-local calendar date.
- General ledger activity for one chart-of-accounts account over an inclusive date range.
- Income statement by revenue and expense account over an inclusive date range.
- Direct-method cash-flow statement by activity classification, currency and inclusive date range.

These reports do not create, update, reverse or otherwise mutate financial records. The journal remains the accounting source of truth. Fiscal-period closing journals and their linked reversals are excluded from income-statement totals so original operating results remain visible; the general ledger still includes them for auditability. The separate as-of balance sheet endpoint is documented in `docs/BALANCE_SHEET_REPORT_API_V1.md` (PR #36).

## Endpoints

All routes require an authenticated operator with `billing:read`. Tenant identity comes only from the authenticated operator session.

### Trial balance

`GET /operator/reports/accounting/trial-balance?as_of=2026-12-31`

Returns all tenant chart-of-accounts entries, including accounts with zero activity, and their cumulative debit/credit totals and normal-side balances through the end of the requested date.

CSV export:

`GET /operator/reports/accounting/trial-balance.csv?as_of=2026-12-31`

- Reuses the same tenant-local as-of trial-balance calculation and exports every account row plus one summary row per currency.
- Account rows include account type, active status, debit/credit totals and normal-balance amount. Currency summary rows include debit total, credit total and their difference.
- Currencies are never combined and no FX conversion is performed.
- The export is capped at 500 accounts. Larger reports return HTTP 422 rather than silently truncating; use the JSON endpoint for the full report.
- Untrusted account names are escaped against spreadsheet formula injection. CSV responses use safe attachment, no-store and nosniff headers.
- The export is read-only and does not claim statutory/tax compliance.

PDF export:

`GET /operator/reports/accounting/trial-balance.pdf?as_of=2026-12-31`

- Produces an A4 landscape PDF containing every chart-of-accounts entry, including zero-activity accounts, with account type, active status, debit/credit totals and normal-balance amount.
- Includes a separate debit/credit/difference summary for each currency. Currencies are never combined and no FX conversion is performed.
- Reuses the same tenant-local as-of report calculation and authenticated `billing:read` authorization.
- The export is capped at 500 accounts. Larger reports return HTTP 422 rather than silently truncating; use the JSON endpoint for the full report.
- Responses use an attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- The PDF is a read-only management report and does not claim statutory/tax compliance.

XLSX export:

`GET /operator/reports/accounting/trial-balance.xlsx?as_of=2026-12-31`

- Produces a workbook with Report Info, Accounts and Currency Totals worksheets.
- Includes every chart-of-accounts entry, including zero-activity accounts, with account type, active status, currency, debit/credit totals and normal-balance amount.
- Currency totals remain separate; monetary values are numeric Excel cells with four-decimal display precision.
- Untrusted text beginning with spreadsheet formula characters is stored as literal text, not executable formulas.
- The export is capped at 500 accounts and returns HTTP 422 rather than silently truncating. The JSON endpoint remains available for larger reports.
- Requires authenticated `billing:read`; responses use an XLSX attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- This is a read-only management report, not a statutory/tax compliance claim.

XLSX export:

`GET /operator/reports/accounting/balance-sheet.xlsx?as_of=2026-12-31`

- Produces Report Info, Accounts and Currency Totals worksheets with assets, liabilities and equity account detail.
- Includes the as-of date, tenant timezone, earnings basis, balance status, debit/credit totals and normal balances.
- Currency totals include assets, liabilities, equity accounts, unclosed accumulated earnings, total equity, total liabilities/equity and balance difference.
- Monetary values are numeric Excel cells with four-decimal display precision. Untrusted formula-leading text is stored as literal text.
- Enforces a 500-account hard cap with HTTP 422 rather than silently truncating; requires authenticated `billing:read` and returns safe XLSX attachment/no-store/nosniff headers.
- Read-only management report; no FX conversion or statutory/tax compliance claim.

### Income statement

`GET /operator/reports/accounting/income-statement?date_from=2026-01-01&date_to=2026-12-31`

Returns revenue and expense account activity for the inclusive date range and net income by currency.

CSV export:

`GET /operator/reports/accounting/income-statement.csv?date_from=2026-01-01&date_to=2026-12-31`

PDF export:

`GET /operator/reports/accounting/income-statement.pdf?date_from=2026-01-01&date_to=2026-12-31`

- Produces an A4 landscape PDF with a separate revenue/expense/net-income summary for each currency and detailed revenue/expense account activity.
- Includes the inclusive date range, tenant timezone, debit/credit totals and reported account amounts.
- Reuses the same tenant-local posted/reversed journal calculation and authenticated `billing:read` authorization.
- The export is capped at 500 accounts. Larger reports return HTTP 422 rather than silently truncating; use the JSON endpoint for the full report.
- Responses use an attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- The PDF is a read-only management report and does not claim statutory/tax compliance.

- Reuses the same tenant-local posted/reversed journal calculation and exports revenue/expense account detail plus one summary row per currency.
- Currency summary rows include revenue, expense and net income. Currencies are never combined and no FX conversion is performed.
- The export is capped at 500 accounts. Larger reports return HTTP 422 rather than silently truncating; use the JSON endpoint for the full report.
- Untrusted account names are escaped against spreadsheet formula injection. CSV responses use safe attachment, no-store and nosniff headers.
- The export is read-only and does not claim statutory/tax compliance.

XLSX export:

`GET /operator/reports/accounting/income-statement.xlsx?date_from=2026-01-01&date_to=2026-12-31`

- Produces Report Info, Accounts and Currency Totals worksheets with revenue/expense account detail and net income by currency.
- Includes debit/credit totals and reported amounts; monetary values are numeric Excel cells with four-decimal display precision.
- Currency totals are separate and never converted or combined. Untrusted formula-leading text is stored as literal text.
- Enforces a 500-account hard cap with HTTP 422 rather than silently truncating; requires authenticated `billing:read` and returns safe XLSX attachment/no-store/nosniff headers.
- Read-only management report; no FX conversion or statutory/tax compliance claim.

### Cash flow statement

`GET /operator/reports/accounting/cash-flow-statement?date_from=2026-12-01&date_to=2026-12-31`

PDF export:

`GET /operator/reports/accounting/cash-flow-statement.pdf?date_from=2026-12-01&date_to=2026-12-31`

- Renders the existing direct-method cash-flow calculation for the inclusive tenant-local date range.
- Includes opening cash, operating/investing/financing flows, unclassified amounts, net change, closing cash and reconciliation status separately for each currency.
- Lists the configured effective-dated cash-equivalent accounts included in the report.
- Preserves posted/reversed journal basis and classification completeness indicators. Currency totals are not combined and no FX conversion is performed.
- Enforces a 500 cash-equivalent-account PDF cap with HTTP 422; use the JSON endpoint for larger reports.
- Requires authenticated `billing:read`; responses use safe PDF attachment headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Read-only management report; it does not claim statutory/tax compliance.



Returns opening and closing cash, operating/investing/financing net cash flows, unclassified movement and reconciliation by currency. Account classification setup and effective-date behavior are documented in `docs/CASH_FLOW_STATEMENT_API_V1.md`.

XLSX export:

`GET /operator/reports/accounting/cash-flow-statement.xlsx?date_from=2026-12-01&date_to=2026-12-31`

- Produces Report Info, Cash Accounts and Currency Totals worksheets using the existing direct-method report.
- Includes opening cash, operating/investing/financing flows, unclassified flow and movement, net change, closing and ledger closing cash, reconciliation difference/status and classification completeness.
- Cash-equivalent accounts retain their currency identity. Each currency is summarized separately with no FX conversion.
- Monetary values are numeric Excel cells with four-decimal display precision. Untrusted formula-leading text is stored as literal text.
- Enforces a 500-cash-account hard cap with HTTP 422 rather than silently truncating; requires authenticated `billing:read` and returns safe XLSX attachment/no-store/nosniff headers.
- Read-only management report; no statutory/tax compliance claim.

### Accounts receivable aging

`GET /operator/reports/accounting/accounts-receivable-aging?as_of=2026-12-31&limit=100&offset=0`

Returns issued invoices with positive outstanding receivables as of the tenant-local date, including current, 1-30, 31-60, 61-90 and 91+ day overdue buckets. Balances include debit/credit notes, payment allocations and allocation reversals recorded by the cutoff. Currency totals remain separate. See `docs/AR_AGING_REPORT_API_V1.md`.


XLSX export:

`GET /operator/reports/accounting/accounts-receivable-aging.xlsx?as_of=2026-12-31`

- Produces Report Info, Invoices and Currency Aging worksheets from the same historical as-of receivables calculation.
- Includes invoice/customer snapshots, issue and due dates, debit/credit notes, allocations and reversals, outstanding amount, days overdue and aging bucket.
- Currency Aging contains invoice count, total outstanding and each aging bucket separately per currency. Monetary values are numeric Excel cells with four-decimal display precision; untrusted formula-leading text is stored literally.
- Enforces a 500-outstanding-invoice hard cap with HTTP 422; use the paginated JSON endpoint or narrow the as-of report for larger results.
- Requires authenticated `billing:read`; responses use safe XLSX attachment, no-store and nosniff headers. Read-only report with no FX conversion or statutory/fiscal compliance claim. See `docs/AR_AGING_REPORT_API_V1.md`.

### General ledger

`GET /operator/reports/accounting/accounts/{account_id}/ledger?date_from=2026-12-01&date_to=2026-12-31&limit=100&offset=0`

Returns account metadata, opening balance before the date range, paginated journal-line activity with running normal-side balance, closing balance for the full range, and total row count.

Pagination bounds are `limit=1..500` and `offset=0..1000000`.

CSV export:

`GET /operator/reports/accounting/accounts/{account_id}/ledger.csv?date_from=2026-12-01&date_to=2026-12-31`

- Reuses the same tenant-scoped general-ledger calculation and exports a report summary row plus every transaction line, including journal reference/description, effective timestamp, line side/amount, memo and running balance.
- Includes opening balance, closing balance and total line count. Tenant-local inclusive date boundaries and normal-side balance semantics are unchanged.
- The export is capped at 500 journal lines. Larger reports return HTTP 422 rather than silently truncating; use the paginated JSON endpoint for larger ledgers.
- Untrusted account/journal text is escaped against spreadsheet formula injection. CSV responses use a UUID-based safe attachment filename, no-store and nosniff headers.
- The export is read-only and does not claim statutory/tax compliance.

PDF export:

`GET /operator/reports/accounting/accounts/{account_id}/ledger.pdf?date_from=2026-12-01&date_to=2026-12-31`

- Produces an A4 landscape PDF with account identity/type/currency, tenant timezone, opening and closing normal-side balances, and journal-line activity.
- Each activity row includes effective timestamp, journal reference/description, line number, side, amount, memo and running balance.
- Reuses the same tenant-scoped general-ledger calculation and authenticated `billing:read` authorization.
- The export is capped at 500 journal lines. Larger reports return HTTP 422 rather than silently truncating; use the paginated JSON endpoint for larger ledgers.
- Responses use a UUID-based attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- The report is read-only, preserves tenant-local inclusive date boundaries and normal-balance semantics, and does not combine currencies or perform FX conversion. It is not a statutory/tax compliance claim.

XLSX export:

`GET /operator/reports/accounting/accounts/{account_id}/ledger.xlsx?date_from=2026-12-01&date_to=2026-12-31`

- Produces Report Info, Summary and Transactions worksheets for the selected account.
- Includes account identity/type/currency, tenant timezone, inclusive date range, opening/closing balances, total line count and journal-line activity with effective timestamp, reference, description, side, amount, memo and running balance.
- Monetary values are numeric Excel cells with four-decimal display precision. Untrusted formula-leading text is stored as literal text.
- Reuses the tenant-scoped general-ledger service and authenticated `billing:read` authorization. Currency is not converted or combined.
- The export is capped at 500 journal lines and returns HTTP 422 rather than silently truncating; use the paginated JSON endpoint for larger ledgers.
- Responses use a UUID-based XLSX attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Read-only management report, not a statutory/tax compliance claim.

## Accounting semantics

- Only journal entries in `posted` or `reversed` states contribute. Draft journals never contribute.
- A journal that was posted and later reversed remains part of historical journal history. The linked posted reversal is also included. The two entries cancel in periods containing both; a prior period before the reversal retains the original posted effect.
- Normal balance is debit minus credit for assets and expenses, and credit minus debit for liabilities, equity and revenue.
- Income statement revenue is credit minus debit; expense is debit minus credit.
- Each currency is reported separately. The API never adds BDT, USD or other currencies into a single total and does not perform FX conversion.
- Date filters use the tenant's configured timezone. `date_to` is inclusive through the end of that local calendar day.
- Monetary values are serialized as decimal strings. No binary floating-point arithmetic is used.

### Ledger journal explorer

The read-only journal list and detail endpoints are documented in `docs/LEDGER_JOURNAL_API_V1.md`. They expose posted/reversed history only and require `billing:read`.

## Deliberate exclusions

- Automatic retained-earnings closing entries and roll-forward.
- Tax returns, VAT reporting, fiscal receipt compliance and jurisdiction-specific accounting rules.
- Budgets, forecasts, revenue recognition schedules and deferred revenue.
- Consolidated multi-currency reports or FX translation.
- Scheduled delivery is available for Balance Sheet, Income Statement and Cash Flow Statement XLSX exports only. Tenant branding and statutory/tax compliance remain separate milestones.
- Automatic post-close adjustment and reopening workflows. Fiscal-period close controls are documented separately in `docs/FISCAL_PERIOD_API_V1.md` (PR #37).

These exclusions are separate milestones and must not be inferred from the six read-only accounting reports in this API scope.

Cash Flow Statement v1 is merged in PR #41. It adds effective-dated cash-flow account classifications and a read-only direct-method report. It does not alter journals or perform FX conversion. See `docs/CASH_FLOW_STATEMENT_API_V1.md`.


## Scheduled accounting report delivery v1

The API supports recurring delivery of the three financial statement XLSX exports. Schedules are tenant-scoped, use an IANA timezone and local wall-clock send time, and can be daily, weekly or monthly. The worker sends the previous completed local calendar period.

All endpoints require an authenticated operator with `billing:read`. Tenant identity always comes from the operator session. Mutating requests also require the existing CSRF token and allowed Origin.

### Create a schedule

`POST /operator/report-schedules/accounting`

Example daily Balance Sheet:

```json
{
  "report_type": "balance_sheet",
  "frequency": "daily",
  "timezone": "Asia/Dhaka",
  "send_time": "07:30",
  "recipient_user_id": "<active-tenant-operator-uuid>"
}
```

For weekly schedules provide `weekday` (Monday=0 through Sunday=6). For monthly schedules provide `month_day` (1..28). Daily schedules accept neither field. Recipients must be active tenant members with a role that has `billing:read`; arbitrary email addresses are not accepted.

Supported report types are `balance_sheet`, `income_statement` and `cash_flow_statement`. Format is XLSX in v1. Daily reports cover the previous local calendar day; weekly reports cover the previous Monday-Sunday week; monthly reports cover the previous calendar month. Balance Sheet uses the last date of that completed period.

### List, pause, resume and disable

- `GET /operator/report-schedules/accounting`
- `POST /operator/report-schedules/accounting/{schedule_id}/pause`
- `POST /operator/report-schedules/accounting/{schedule_id}/resume`
- `DELETE /operator/report-schedules/accounting/{schedule_id}` (soft-disables the schedule; existing delivery history is retained)

### Delivery history

`GET /operator/report-schedules/accounting/deliveries?limit=50&offset=0`

Returns tenant-scoped status, scheduled period, recipient email, attempts, delivery timestamp and a bounded error code. It never returns report attachment bytes.

### Delivery guarantees and limits

The worker uses a separate durable queue with fenced leases, bounded exponential retry and dead-letter retention. It rechecks recipient membership and billing-report permission immediately before generation. Reports are limited to 500 account/cash-account rows, matching the interactive export cap. SMTP uses STARTTLS and certificate validation. Delivery is at-least-once; SMTP cannot provide an exactly-once guarantee if a process crashes after server acceptance but before the success record commits.

Schedules do not send to arbitrary external addresses, and v1 does not provide CSV/PDF delivery, report branding, FX conversion or statutory/tax compliance claims.
