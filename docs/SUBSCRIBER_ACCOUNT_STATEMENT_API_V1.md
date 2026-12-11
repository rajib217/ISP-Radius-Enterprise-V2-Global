# Subscriber Account Statement API v1

Status: JSON statement API merged in PR #53; PDF export proposed in PR for subscriber statement PDF v1.

## Endpoint

`GET /operator/reports/billing/subscribers/{subscriber_id}/account-statement?date_from=2026-12-01&date_to=2026-12-31&limit=100&offset=0`

Requires an authenticated operator with `billing:read`. Tenant identity is derived from the operator session. The endpoint is read-only and does not create allocations, adjustments, refunds or journals.

## Date and balance semantics

- `date_from` and `date_to` are inclusive calendar dates in the tenant's configured IANA timezone.
- The opening balance is the cumulative receivable movement strictly before the tenant-local start of `date_from`.
- Period activity includes immutable financial events from the local start of `date_from` through, but not including, the local start of the day after `date_to`.
- Closing balance equals opening balance plus period debits minus period credits.
- Every currency is calculated and displayed independently. The API never performs FX conversion or adds unlike currencies.
- Historical results use each event's recorded timestamp. Current invoice status or mutable balance is not substituted for historical activity.

## Statement transactions

The statement is an accounts-receivable view for one tenant-owned subscriber:

| Event | Debit | Credit |
|---|---:|---:|
| Issued invoice | Invoice total | |
| Debit note | Note amount | |
| Credit note | | Note amount |
| Payment allocation | | Allocation amount |
| Allocation reversal | Reversed amount | |
| Invoice void | | Original invoice total |

A voided invoice remains visible as its original issue debit and a separate void credit. The linked journal reversal is the accounting source for the void event, and the statement preserves both sides of the history.

Unallocated payment credit and refunds are not included in this receivable statement: they affect the customer-credit liability/cash side, not the invoice receivable balance. Refunds do not silently reduce invoice receivables.

## Response

- `subscriber`: tenant-owned subscriber ID, current display name and username.
- `date_from`, `date_to`, and tenant `timezone`.
- `items`: paginated immutable event rows with occurrence timestamp, type, reference, description, currency, debit, credit, source identity and currency-specific running balance.
- `total`: number of statement transactions in the requested period across currencies.
- `currency_totals`: per-currency opening balance, period debits, period credits, closing balance and period transaction count.
- `limit` and `offset`.

Pagination is bounded to `limit=1..500` and `offset=0..1000000`. Running balances are computed over the complete ordered period before pagination, so they remain stable across pages. Monetary values use PostgreSQL NUMERIC/Decimal and serialize as decimal strings.

A subscriber UUID belonging to another tenant is indistinguishable from a missing subscriber. Invalid date ranges or pagination are rejected. No customer-facing portal, statement PDF, email delivery, FX conversion or tax/statutory statement claim is included.


## PDF export

`GET /operator/reports/billing/subscribers/{subscriber_id}/account-statement/pdf?date_from=2026-12-01&date_to=2026-12-31`

Returns an A4 landscape PDF attachment with subscriber identity, tenant-local date range and timezone, currency-separated opening/debit/credit/closing totals, and transaction-level running balances. It uses the same tenant-scoped statement service and `billing:read` authorization as the JSON endpoint. PDF export is bounded to 500 transactions. If the requested period contains more than 500 rows, the endpoint returns HTTP 422 rather than silently generating an incomplete statement. Narrow the date range to export a complete statement. Responses use `application/pdf`, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. The renderer performs no database access or mutation and escapes untrusted text.
