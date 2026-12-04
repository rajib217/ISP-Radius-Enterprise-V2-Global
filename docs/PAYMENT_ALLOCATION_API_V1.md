# Payment Allocation and Customer Credit API v1

Status: implementation under review on `feature/payment-allocation-credit-v1`. Not production-ready until PostgreSQL integration, Ruff, FreeRADIUS REST and Ubuntu 24.04 CI pass.

## Accounting treatment

Payment intake and invoice settlement remain separate. A confirmed payment initially posts debit to a settlement asset and credit to the customer-credit liability. Allocation transfers that liability against the invoice receivable:

- Debit customer-credit liability.
- Credit accounts-receivable asset.

Each allocation has its own immutable, balanced journal. Allocation never credits revenue a second time. Revenue was recognized when the invoice was issued.

## Allocate a payment

`POST /operator/payments/{payment_id}/allocations`

Headers: `Idempotency-Key`, `X-CSRF-Token`.

Body:

```json
{
  "invoice_id": "00000000-0000-4000-8000-000000000002",
  "amount": "500.0000"
}
```

A payment may be allocated across multiple invoices through multiple requests. An invoice may receive allocations from multiple payments. Partial allocations are supported. A request cannot allocate more than the payment's remaining amount or the invoice's outstanding amount. Payment and invoice must belong to the same subscriber and currency.

The operator must have `billing:write`. The tenant is derived from the authenticated session, never from the body. The request uses the existing origin and CSRF guards. The idempotency digest is bound to tenant, operator, payment, invoice and amount.

## Invoice balance

`GET /operator/invoices/{invoice_id}/balance`

Returns invoice total, allocated amount and outstanding amount, scoped to the authenticated tenant.

## Customer credit

`GET /operator/subscribers/{subscriber_id}/credit`

Returns received, allocated and available customer credit grouped by currency. Credit is derived from immutable confirmed payments minus immutable allocations. No independently mutable balance counter is maintained.

## Concurrency and integrity

- Payment and invoice rows are locked before checking available payment and invoice balances.
- The database trigger independently locks both records and rejects over-allocation, cross-subscriber allocation, draft-invoice allocation and any mismatch with the posted balanced journal.
- Allocation rows are append-only. Corrections require a later controlled reversal/refund workflow, not editing allocation history.
- Currency-specific composite foreign keys prohibit cross-currency links.
- Each allocation and journal is created in one PostgreSQL transaction.
- The service uses Decimal and PostgreSQL NUMERIC(19,4); binary floating-point is not accepted.

## Deliberate exclusions

Refunds, chargebacks, allocation reversal, credit notes, receipt generation, write-offs, tax, FX, fiscal close, and provider settlement reconciliation are separate future milestones.
