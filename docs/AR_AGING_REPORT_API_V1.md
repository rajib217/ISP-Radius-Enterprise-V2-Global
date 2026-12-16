# Accounts Receivable Aging Report API v1

Status: implemented on `main`; JSON report, bounded CSV export and bounded PDF export are available.

## Endpoint

`GET /operator/reports/accounting/accounts-receivable-aging?as_of=2026-12-31&limit=100&offset=0`

Requires an authenticated operator with `billing:read`. Tenant identity is derived only from the operator session. The endpoint is read-only and does not allocate payments, issue notes or modify ledger records.

## As-of accounting rules

- `as_of` is inclusive through the end of that calendar date in the tenant's configured IANA timezone.
- Only issued invoices with `issued_at` before the tenant-local cutoff are included. Draft invoices and invoices issued after the cutoff are excluded.
- Outstanding amount is calculated per invoice as invoice total, plus debit notes issued by the cutoff, minus credit notes issued by the cutoff, minus payment allocations created by the cutoff, plus allocation reversals created by the cutoff.
- An allocation reversal is counted only when its original allocation also existed by the cutoff.
- Payments that have not been allocated to an invoice do not reduce that invoice's receivable. Unallocated customer credit remains a separate liability balance.
- Only positive outstanding invoices appear in the detail list and aging totals. Fully settled invoices are omitted.
- Historical report results are derived from immutable event timestamps. Current balances are not substituted for historical as-of balances.

## Aging buckets

Aging is based on the invoice due date compared with `as_of`:

- `current`: due date is on or after `as_of`.
- `days_1_30`: 1 through 30 days overdue.
- `days_31_60`: 31 through 60 days overdue.
- `days_61_90`: 61 through 90 days overdue.
- `days_91_plus`: more than 90 days overdue.

## Response

The response includes:

- `as_of` and tenant `timezone`.
- `items`: paginated invoice details with customer snapshot, invoice/due dates, invoice total, debit-note amount, credit-note amount, allocated amount, reversed allocation amount, outstanding amount, days overdue and aging bucket.
- `total`: total number of positive-outstanding invoices across all currencies.
- `currency_totals`: invoice count, total outstanding and aging bucket totals for each currency. Currency amounts are never added together.
- `limit` and `offset`.

Pagination is bounded to `limit=1..500` and `offset=0..1000000`. Monetary values use PostgreSQL NUMERIC/Decimal and are serialized as decimal strings. No FX conversion, collection workflow, write action or scheduled delivery is included.


## CSV export

`GET /operator/reports/accounting/accounts-receivable-aging.csv?as_of=2026-12-31`

- Requires the same authenticated operator session and `billing:read` permission as the JSON report. Tenant identity is derived from the session.
- Exports the same historical as-of calculation and deterministic invoice ordering as the JSON endpoint, with invoice/subscriber identifiers, customer snapshots, dates, currency, invoice/debit/credit/allocation amounts, outstanding amount, days overdue and aging bucket.
- CSV export is capped at 500 invoices. If the report contains more than 500 positive-outstanding invoices, the endpoint returns HTTP 422 instead of silently truncating. Use the paginated JSON endpoint or narrow the as-of report.
- Uses UTF-8 CSV, attachment download headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Untrusted text cells that could be interpreted as spreadsheet formulas are prefixed with an apostrophe. The export is read-only and preserves per-currency amounts without FX aggregation.


## PDF export

`GET /operator/reports/accounting/accounts-receivable-aging.pdf?as_of=2026-12-31`

- Requires the same authenticated operator session and `billing:read` permission; tenant identity is derived from the operator session.
- Renders the same historical as-of report, including per-currency aging summaries and invoice-level outstanding detail, in a multi-page A4 landscape PDF.
- PDF export is capped at 500 outstanding invoices. Larger reports return HTTP 422 instead of silently truncating; narrow the as-of report or use the paginated JSON endpoint.
- Uses a deterministic server-side renderer, escapes untrusted text, and returns `application/pdf` with attachment, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff` headers.
- The endpoint is read-only and preserves currency separation. It does not perform FX conversion or claim statutory/fiscal compliance.


## XLSX export

`GET /operator/reports/accounting/accounts-receivable-aging.xlsx?as_of=2026-12-31`

- Requires the same authenticated operator session and `billing:read` permission; tenant identity is derived from the session.
- Produces Report Info, Invoices and Currency Aging worksheets using the same historical as-of receivables calculation.
- Invoice details include customer/subscriber snapshots, issue/due dates, invoice total, debit/credit notes, allocated and reversed payments, outstanding amount, days overdue and aging bucket.
- Currency Aging includes invoice count, total outstanding and current/1-30/31-60/61-90/91+ day totals separately for each currency.
- Monetary amounts are numeric Excel cells with four-decimal display precision. Formula-leading untrusted text is stored as literal text.
- Export is capped at 500 outstanding invoices and returns HTTP 422 rather than silently truncating. Use the paginated JSON endpoint or narrow the as-of report for larger results.
- Uses an XLSX attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff` headers.
- Read-only management export. No FX conversion or statutory/fiscal compliance claim.
