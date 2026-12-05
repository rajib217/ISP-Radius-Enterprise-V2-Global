# Refund API v1

Status: implementation under review on `feature/refund-recording-v1`. This milestone records a refund that has already been paid out; it does not initiate cash, bank, MFS or gateway transfers.

## Accounting treatment

A confirmed payment initially posts:

- Debit the original settlement asset account.
- Credit the original customer-credit liability account.

A refund against unallocated customer credit posts:

- Debit the original customer-credit liability account.
- Credit the original settlement asset account.

The refund service derives both accounts from the immutable original payment journal. It does not consult a mutable posting profile, so later profile changes cannot redirect historical refunds.

## Record an already-paid refund

`POST /operator/payments/{payment_id}/refunds/manual`

Required headers:

- `Idempotency-Key`: 8 to 128 characters.
- `X-CSRF-Token`: existing operator CSRF double-submit token.

Example body:

```json
{
  "amount": "250.0000",
  "refund_channel": "bank_transfer",
  "external_reference": "BANK-REFUND-2026-001",
  "reason": "Refund remaining unallocated customer credit",
  "refunded_at": "2026-12-05T12:30:00+06:00"
}
```

The server derives tenant and actor from the authenticated operator session. Amounts are Decimal-only and stored at four decimal places. The refund channel must match the original payment channel. An external refund reference and reason are mandatory.

The operator must have completed the actual payout outside this API before recording it. A successful API response means the refund evidence and accounting journal were recorded, not that money was transferred.

## Available credit and allocation rule

Refundable credit is calculated as:

`confirmed payment amount - net invoice allocations - previous refunds`

Net invoice allocations equal immutable allocations minus their compensating allocation reversals. A refund cannot consume credit still allocated to an invoice. If an invoice allocation must be undone, reverse that allocation first and then record a refund.

The payment row is locked before the balance is calculated. PostgreSQL repeats the available-credit check in a trigger, serializing refunds against both other refunds and concurrent allocation/reversal activity. A companion allocation trigger subtracts recorded refunds before allowing any later invoice allocation, so refunded credit cannot be reused.

## Read refund history

`GET /operator/payments/{payment_id}/refunds?limit=50&offset=0`

The response contains a bounded, newest-first refund history and total count. Each record includes its amount, currency, channel, external reference, reason, refund timestamp, actor and journal ID.

## Integrity and security

- Tenant and actor are server-derived from the operator session.
- Mutations require existing billing write permission, origin validation and CSRF protection.
- The idempotency key is bound to tenant, actor, payment, amount, channel, external reference, reason and timestamp.
- Reusing an idempotency key with changed request data is rejected.
- The original payment's settlement and customer-credit accounts are derived from its posted journal.
- Refunds are append-only and each creates its own balanced compensating journal.
- Database triggers independently reject refunds beyond unallocated customer credit and verify the source-account journal mapping.
- Audit events record the operator action without storing bank credentials or payment secrets.

## Deliberate exclusions

- Initiating or scheduling external payouts.
- Provider-specific gateway refund APIs, chargebacks or dispute handling.
- Credit/debit notes and invoice adjustments.
- Receipt generation, settlement reconciliation, tax and FX.
- Multi-operator approval workflow. Production deployment must apply its financial dual-control policy before enabling refund write permission.

## Acceptance tests

PostgreSQL integration coverage must verify partial refunds, idempotent replay, allocated-credit protection, over-refund rejection, append-only history, tenant isolation and concurrent attempts against the same payment. CI success does not replace staging payout-process and accounting review.
