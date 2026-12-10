# Accounts Receivable Aging Report API v1

Status: implementation under review on `feature/ar-aging-report-v1`.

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

Pagination is bounded to `limit=1..500` and `offset=0..1000000`. Monetary values use PostgreSQL NUMERIC/Decimal and are serialized as decimal strings. No FX conversion, collection workflow, write action, PDF export or scheduled delivery is included.
