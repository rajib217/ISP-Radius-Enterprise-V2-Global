# Credit Note API v1

Status: implementation under review on `feature/credit-notes-v1`.

## Scope

Credit Note v1 issues an immutable adjustment against the outstanding balance of an already-issued, tax-free invoice. It reduces the invoice receivable and reverses the original service revenue. Issued debit notes increase the outstanding amount available for a later credit note. It does not initiate a refund, edit the invoice, or change the original payment.

Taxed invoices are rejected until tenant tax policy, tax account treatment and jurisdiction-specific rules are implemented. Debit notes are a separate future milestone.

## Accounting treatment

For the original invoice:

- Debit the original accounts-receivable asset.
- Credit the original service-revenue account.

For a credit note:

- Debit the same original service-revenue account.
- Credit the same original accounts-receivable account.

Both accounts are derived from the immutable invoice journal, not from a mutable posting profile. The compensating journal is posted atomically with the credit-note record.

## Issue a credit note

`POST /operator/invoices/{invoice_id}/credit-notes`

Required headers:

- `Idempotency-Key`: 8 to 128 nonblank characters.
- `X-CSRF-Token`: existing operator CSRF double-submit token.

Example body:

```json
{
  "amount": "250.0000",
  "reason": "Service interruption adjustment"
}
```

Tenant and actor are derived from the authenticated operator session. Amounts must be decimal strings and are stored at four decimal places. The API issues the note immediately and returns its immutable note number, amount, currency, reason, issue time and journal reference.

## Outstanding balance and allocation rules

Outstanding invoice value is calculated as:

`invoice total + issued debit notes - net payment allocations - issued credit notes`

Net payment allocations equal immutable allocations minus their compensating reversals. A credit note cannot exceed the remaining outstanding value. PostgreSQL locks the invoice and repeats the limit check in a trigger. A companion payment-allocation trigger subtracts credit notes before permitting a later allocation.

If an invoice has already been paid or the amount to be credited is still allocated, reverse the relevant payment allocation first. That returns the amount to customer credit; the credit note then reduces the invoice receivable. The returned customer credit may be allocated elsewhere or refunded through the separate refund workflow.

## Read credit-note history

`GET /operator/invoices/{invoice_id}/credit-notes?limit=50&offset=0`

The response contains a bounded, newest-first history and total count. Each record includes its number, amount, currency, reason, actor, issue timestamp and journal ID.

## Integrity and security

- Tenant and actor are server-derived from the operator session.
- Mutations require existing billing write permission, origin validation and CSRF protection.
- Idempotency is tenant-scoped and bound to invoice, actor, amount and reason.
- Reusing an idempotency key with changed request data is rejected.
- Credit notes are append-only. Corrections require a separately authorized compensating workflow.
- PostgreSQL enforces invoice outstanding limits, source-account journal mapping, single-currency balanced posting and immutability.
- Allocation and credit-note activity serialize on the invoice row to prevent a concurrent allocation from consuming a credited balance.
- Audit events record the operator action.

## Deliberate exclusions

- Debit notes and invoice increases.
- Taxed invoices, tax credits, withholding and jurisdictional tax treatment.
- Credit notes that exceed invoice outstanding or create a customer-credit liability.
- Automatic payment-allocation reversal. Operators must reverse the relevant allocation explicitly first.
- External refunds, payout initiation, receipts, write-offs, FX and settlement reconciliation.
- Multi-operator approval. Production financial policy must define and enforce the required approval controls before enabling write access.

## Acceptance tests

PostgreSQL integration coverage must verify partial credit notes, idempotent replay, over-credit rejection, allocation balance updates, paid-invoice release workflow, append-only history, tenant isolation and concurrent credit-note versus allocation attempts. CI does not replace tax/accounting policy review or staging acceptance.
