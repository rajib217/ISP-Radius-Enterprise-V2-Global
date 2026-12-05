# Invoice API v1

Status: merged to `main` in PR #23. CI run #618 passed all required jobs; staging acceptance, tenant posting-profile setup and tax-policy configuration remain release gates.

## Authentication and authorization

All endpoints require the existing MFA-verified operator session cookie. Tenant scope is taken only from the server-side operator session. Requests that mutate data require the configured allowed Origin and the existing CSRF double-submit flow using the `operator_csrf` cookie and `X-CSRF-Token` header.

- Draft creation and issue: `billing:write`
- List and detail reads: `invoices:read`

No tenant ID, actor ID, account ID or invoice number is accepted from the browser as authority. The API derives tenant and actor from the operator principal.

## Create a draft

`POST /operator/invoices/drafts`

Required headers:
- `Idempotency-Key`: 8 to 128 characters. The server binds it to the authenticated operator and a SHA-256 digest of the request.
- `X-CSRF-Token`: must match the operator CSRF cookie and stored session digest.

Example body:

```json
{
  "subscriber_id": "00000000-0000-4000-8000-000000000001",
  "due_date": "2026-12-20",
  "service_period_start": "2026-12-01",
  "service_period_end": "2026-12-31",
  "lines": [
    {
      "description": "Monthly broadband service",
      "quantity": "1.0000",
      "unit_price": "0",
      "service_plan_id": "00000000-0000-4000-8000-000000000002",
      "discount_amount": "0.0000",
      "tax_rate": "0"
    }
  ]
}
```

When `service_plan_id` is supplied, the API obtains the price, plan code, name and currency from the tenant-owned service plan. The supplied `unit_price` is ignored for that line; use a decimal string for the field. Manual lines use the supplied unit price. Quantity, unit price and discount use fixed four-decimal precision and Decimal arithmetic. The API rejects non-zero tax rates until a tenant tax policy exists.

A repeated idempotency key with the same request returns the original invoice. Reusing the key for a different request returns a conflict/validation error. Concurrent duplicate requests are serialized inside PostgreSQL.

## Issue a draft

`POST /operator/invoices/{invoice_id}/issue`

Example body:

```json
{
  "issue_date": "2026-12-05"
}
```

Issue runs as one database transaction:
1. Locks the tenant-scoped draft.
2. Refreshes customer and linked service-plan snapshots from current tenant-owned records.
3. Recalculates all line and invoice totals using four-decimal Decimal rounding.
4. Allocates the next invoice number for the tenant and issue year.
5. Requires a matching tenant/currency invoice posting profile.
6. Creates and posts a balanced double-entry journal.
7. Marks the invoice issued and freezes its header and lines.

The invoice posting profile must reference an active asset receivable account and an active revenue account in the same currency. A tax payable liability account is required if taxed invoices are enabled in a future release. No profile is created automatically by this migration.

A failed posting, missing profile, invalid snapshot or database constraint rolls back the invoice number allocation, journal and issue transition together.

## List invoices

`GET /operator/invoices?status=draft&limit=50&offset=0`

Optional filters:
- `status`: `draft` or `issued`
- `subscriber_id`: UUID
- `limit`: 1 to 100, default 50
- `offset`: 0 to 1,000,000, default 0

The response contains `items`, `total`, `limit` and `offset`. Results are tenant-scoped and ordered newest first.

## Read one invoice

`GET /operator/invoices/{invoice_id}`

Returns the invoice header and ordered immutable line snapshots. A UUID belonging to another tenant is indistinguishable from a missing invoice.

## Deliberate v1 exclusions

- Payment intake, gateway callbacks, payment allocation and customer credit.
- Refunds, chargebacks, credit/debit notes, receipts and reconciliation are separate workflows. Credit Note v1 is documented in `docs/CREDIT_NOTE_API_V1.md` and Debit Note v1 in `docs/DEBIT_NOTE_API_V1.md`.
- Invoice voiding or editing after issue.
- Tenant tax policy, statutory tax calculation and fiscal-period close.
- Automatic creation of chart-of-account records or posting profiles.

Do not advertise statutory tax compliance or production billing readiness from this initial invoice milestone.
