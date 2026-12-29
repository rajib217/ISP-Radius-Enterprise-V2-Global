# Invoice API v1

Status: merged to `main` in PR #23. CI run #618 passed all required jobs; staging acceptance, tenant posting-profile setup and tax-policy configuration remain release gates.

## Authentication and authorization

All endpoints require the existing MFA-verified operator session cookie. Tenant scope is taken only from the server-side operator session. Requests that mutate data require the configured allowed Origin and the existing CSRF double-submit flow using the `operator_csrf` cookie and `X-CSRF-Token` header.

- Draft creation and issue: `billing:write`
- List and detail reads: `invoices:read`
- Invoice void: `billing:write` plus recent MFA verification (within 10 minutes)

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


## Void an issued invoice

`POST /operator/invoices/{invoice_id}/void`

Required headers:
- `Idempotency-Key`: 8 to 128 characters. The server binds the key to the tenant, invoice, authenticated operator and reason.
- `X-CSRF-Token`: required by the existing operator session/CSRF flow.

Example body:

```json
{
  "reason": "Invoice issued in error before settlement"
}
```

Voiding is allowed only for an issued invoice with no payment-allocation history and no credit/debit notes. Any allocation row blocks voiding, even if it was later reversed. An invoice with settlement or adjustment history must be corrected through the existing credit-note workflow, not voided.

The operation requires recent MFA verification within 10 minutes. In one transaction the service locks the invoice, verifies that it is unsettled, creates an exact account/currency/amount reversal of the original invoice journal, marks the original journal reversed, posts the linked reversal and records an append-only void event. The issued invoice's number, dates, lines, totals and original journal link remain unchanged. Only its status and void metadata are added.

A repeated request with the same idempotency key and identical actor/reason returns the original voided invoice. Reusing the key for different request data returns a conflict. Voided invoices remain visible in invoice history and can never be re-issued or edited.

This operation records an accounting void, not a payment refund. It does not delete the original invoice or its journal history.

## List invoices

`GET /operator/invoices?status=draft&limit=50&offset=0`

Optional filters:
- `status`: `draft`, `issued` or `void`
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
- Editing an issued or void invoice; voiding invoices with any settlement or adjustment history.
- Tenant tax policy, statutory tax calculation and fiscal-period close.
- Automatic creation of chart-of-account records or posting profiles.

Do not advertise statutory tax compliance or production billing readiness from this initial invoice milestone.


## Download an issued invoice PDF

`GET /operator/invoices/{invoice_id}/pdf`

The endpoint uses the existing `invoices:read` permission and authenticated operator session. Tenant scope is derived from the session; an invoice belonging to another tenant is returned as not found.

Issued and void invoices can be exported. Draft invoices return HTTP 409. Voided invoices remain exportable and are clearly marked `VOID`, with the recorded void timestamp and reason, while preserving the original issued invoice snapshot.

The PDF is generated from the immutable invoice header and line snapshots returned by the tenant-scoped invoice service. It does not query additional subscriber/plan data, write to the database, issue an invoice, or alter accounting records. The response is an `application/pdf` attachment with `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.

The document includes invoice number/status, subscriber snapshot, issue/due dates, service period, ordered line items, subtotal, discount, tax and total. Untrusted text is escaped before PDF rendering. The document is a reproduction of the issued invoice record and does not claim statutory tax or jurisdiction-specific fiscal compliance.


## Credit note PDF export v1

`GET /operator/credit-notes/{credit_note_id}/pdf`

- Requires the authenticated operator session and `invoices:read` permission.
- The credit note and its source invoice are both loaded using the tenant ID from the operator principal. Cross-tenant or unknown IDs return 404.
- Returns a PDF attachment containing the immutable credit-note number, issue timestamp, amount, currency and reason, together with source invoice and subscriber snapshot context.
- Response headers include `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Rendering is read-only and does not alter the credit note, invoice, journal or receivable balance.
- The PDF reproduces the recorded credit note; it is not a tax invoice or a claim of jurisdiction-specific fiscal compliance.


## Debit note PDF export v1

`GET /operator/debit-notes/{debit_note_id}/pdf`

- Requires the authenticated operator session and `invoices:read` permission.
- The debit note and its source invoice are both loaded using the tenant ID from the operator principal. Cross-tenant or unknown IDs return 404.
- Returns a PDF attachment containing the immutable debit-note number, issue timestamp, amount, currency and reason, together with source invoice and subscriber snapshot context.
- Response headers include `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Rendering is read-only and does not alter the debit note, invoice, journal or receivable balance.
- The PDF reproduces the recorded debit note; it is not a tax invoice or a claim of jurisdiction-specific fiscal compliance.
