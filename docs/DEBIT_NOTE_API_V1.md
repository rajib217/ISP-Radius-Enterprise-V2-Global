# Debit Note API v1

Status: implementation under review on `feature/debit-notes-v1`.

## Scope

Debit Note v1 issues an immutable adjustment that increases the receivable on an already-issued, tax-free invoice. It can be issued even if the original invoice has been paid. The resulting outstanding amount can then be settled through the existing payment allocation workflow.

Taxed invoices are rejected until tax account treatment and jurisdiction-specific rules are implemented.

## Accounting treatment

For the original invoice:

- Debit the original accounts-receivable asset.
- Credit the original service-revenue account.

For a debit note:

- Debit the same original accounts-receivable asset.
- Credit the same original service-revenue account.

Both accounts are derived from the immutable invoice journal, not from a mutable posting profile. The compensating journal is posted atomically with the debit-note record.

## Issue a debit note

`POST /operator/invoices/{invoice_id}/debit-notes`

Required headers:

- `Idempotency-Key`: 8 to 128 nonblank characters.
- `X-CSRF-Token`: existing operator CSRF double-submit token.

Example body:

```json
{
  "amount": "125.0000",
  "reason": "Additional approved service charge"
}
```

Tenant and actor are derived from the authenticated operator session. Amounts must be decimal strings and are stored at four decimal places. The API issues the note immediately and returns its immutable number, amount, currency, reason, issue time and journal reference.

## Outstanding balance and allocation rules

Outstanding invoice value is calculated as:

`invoice total + issued debit notes - net payment allocations - issued credit notes`

Net payment allocations equal immutable allocations minus their compensating reversals. A debit note increases the invoice receivable and can be settled by a later payment allocation. PostgreSQL locks the invoice and independently applies the adjustment-aware balance when accepting a new allocation.

Credit-note limits also include issued debit notes, so a credit note can offset a previously issued debit note without exceeding the remaining receivable.

## Read debit-note history

`GET /operator/invoices/{invoice_id}/debit-notes?limit=50&offset=0`

The response contains a bounded, newest-first history and total count. Each record includes its number, amount, currency, reason, actor, issue timestamp and journal ID.

## Integrity and security

- Tenant and actor are server-derived from the operator session.
- Mutations require existing billing write permission, origin validation and CSRF protection.
- Idempotency is tenant-scoped and bound to invoice, actor, amount and reason.
- Reusing an idempotency key with changed request data is rejected.
- Debit notes are append-only. Corrections require a separately authorized compensating workflow.
- PostgreSQL enforces issued-invoice, tax-free, currency, source-account journal mapping, balanced posting and immutability.
- Debit note, credit note and payment-allocation operations serialize on the invoice row to protect the adjusted receivable.
- Audit events record the operator action.

## Deliberate exclusions

- Taxed invoices, tax adjustments, withholding and jurisdictional tax treatment.
- Arbitrary invoice-line edits or changes to the original invoice snapshot.
- Refunds, receipts, write-offs, FX and settlement reconciliation.
- Multi-operator approval. Production financial policy must define and enforce the required approval controls before enabling write access.

## Acceptance tests

PostgreSQL integration coverage must verify debit-note posting, idempotent replay, adjustment-aware outstanding balances, subsequent payment allocation, credit-note offset, append-only history and tenant isolation. CI does not replace accounting policy review or staging acceptance.


## Download a debit note PDF

`GET /operator/debit-notes/{debit_note_id}/pdf`

- Requires the authenticated operator session and `invoices:read` permission.
- Loads the debit note and its source invoice using the tenant ID from the operator principal. Cross-tenant or unknown IDs return 404.
- Returns a deterministic A4 PDF attachment containing the immutable debit-note number, issue timestamp, amount, currency and reason, plus source invoice and subscriber snapshot context.
- Response headers include `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Rendering is read-only, escapes untrusted text and does not change the debit note, invoice, journal or receivable balance.
- The document reproduces the recorded debit note. It is not a tax invoice or a claim of jurisdiction-specific fiscal compliance.
