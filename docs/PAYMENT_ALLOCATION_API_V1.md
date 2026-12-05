# Payment Allocation API v1

Status: merged to `main` in PR #26. CI run #702 passed PostgreSQL integration/concurrency, Ruff, FreeRADIUS REST and Ubuntu 24.04 package validation. Live operational acceptance and posting-profile setup remain release gates.

## Accounting treatment

A confirmed payment is first posted as:

- Debit settlement asset.
- Credit customer-credit liability.

Allocating that credit to an issued invoice posts:

- Debit customer-credit liability.
- Credit accounts receivable.

Reversing an allocation posts a compensating journal:

- Debit accounts receivable.
- Credit customer-credit liability.

Original allocation and reversal rows are append-only. Reversals may be partial. A reversal never edits the original allocation or payment. Refunds and outgoing money are separate workflows.

## Create an allocation

`POST /operator/payments/{payment_id}/allocations`

Required headers:
- `Idempotency-Key`: 8 to 128 characters.
- `X-CSRF-Token`: existing operator CSRF double-submit token.

Example body:

```json
{
  "invoice_id": "00000000-0000-4000-8000-000000000001",
  "amount": "750.0000",
  "reason": "Apply customer advance to December invoice"
}
```

The server derives tenant and actor from the operator session. Payment and invoice must belong to the same tenant and subscriber, use the same currency, and the invoice must be issued. The payment must be confirmed and have sufficient unallocated credit. The invoice must have sufficient outstanding amount.

The operation locks the payment row and then invoice row in a consistent order, calculates current net allocations, posts the journal and inserts the immutable allocation in one transaction. PostgreSQL repeats the balance and context checks in a trigger, protecting direct database writers and concurrent workers.

The idempotency key is bound to tenant, operator, payment, invoice, amount and reason. A retry returns the original allocation; reuse with different request data is rejected.

## Reverse an allocation

`POST /operator/payments/{payment_id}/allocations/{allocation_id}/reverse`

Example body:

```json
{
  "amount": "250.0000",
  "reason": "Correct allocation applied to the wrong billing period"
}
```

The payment path ID must match the allocation's payment. Reversal amount cannot exceed the allocation's remaining unreversed amount. Multiple partial reversals are supported. Each reversal gets its own immutable row, idempotency identity and balanced compensating journal.

## Read balances and allocation history

- `GET /operator/payments/{payment_id}/credit-balance`: payment amount, net allocated amount and available customer credit.
- `GET /operator/payments/{payment_id}/allocations`: paginated allocation history, including reversal history.
- `GET /operator/invoices/{invoice_id}/balance`: issued invoice total, net allocated amount, credited amount, debited amount and outstanding amount.

Net allocated amount is the sum of immutable allocations minus the sum of their compensating reversals. Invoice outstanding is invoice total plus issued debit notes minus net allocations and issued credit notes. Available payment credit is payment amount minus net allocations and recorded refunds. Refunded credit cannot be allocated again, and a credited invoice balance cannot be allocated again. The client never submits an outstanding balance or available-credit figure.

## Concurrency and tenant isolation

Payment and invoice row locks serialize competing allocations. A payment cannot be over-allocated across multiple invoices, and an invoice cannot be over-allocated across multiple payments. Reversal uses the same payment-then-invoice lock order. Database triggers independently verify the original source-journal account mapping and reject allocations beyond either remaining balance and reversals beyond the remaining allocation.

All queries and foreign keys are tenant-scoped. A payment and invoice belonging to different subscribers cannot be linked, even inside the same tenant.

## Preconditions and exclusions

- Configure a tenant/currency payment posting profile with an active customer-credit liability account.
- Configure the tenant/currency invoice posting profile with an active accounts-receivable asset account.
- Payment and invoice must already be confirmed/issued.
- Refund recording is a separate workflow documented in `docs/REFUND_API_V1.md`; this allocation API does not initiate or record payouts.
- Credit and debit notes are issued through their separate workflows in `docs/CREDIT_NOTE_API_V1.md` and `docs/DEBIT_NOTE_API_V1.md`; this allocation API does not issue them. Receipts, write-offs, tax adjustments and foreign-exchange handling are not included.
- This API does not transfer money. It only moves a previously recorded customer credit balance against an issued receivable.
