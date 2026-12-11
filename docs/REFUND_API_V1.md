# Refund API v1 and dual-control approvals

Status: refund recording requires an independently approved request. This workflow records a refund already paid outside the platform. It never initiates a cash, bank, MFS or gateway transfer.

## Workflow

1. A billing operator creates a request with `POST /operator/payments/{payment_id}/refund-approval-requests`.
2. The request reserves the amount against the payment's unallocated customer credit. The default approval window is four hours.
3. A different tenant operator with `billing:refund:approve` decides the request using `POST /operator/refund-approval-requests/{request_id}/decision`. The approver must have completed MFA within the previous ten minutes.
4. The original requester records the already-paid refund through `POST /operator/payments/{payment_id}/refunds/manual`, supplying the approved `approval_request_id` and the exact approved terms.
5. Recording consumes the approval and creates the balanced compensating journal in the same transaction.

The requester cannot approve or reject their own request. Approval does not mean money has been transferred. Payout evidence and actual external execution remain the operator's responsibility.

## Create a request

Required header: `Idempotency-Key` (8 to 128 characters), plus the existing `X-CSRF-Token`.

```json
{
  "amount": "250.0000",
  "refund_channel": "bank_transfer",
  "external_reference": "BANK-REFUND-2026-001",
  "reason": "Refund remaining unallocated customer credit",
  "refunded_at": "2026-12-11T12:30:00+06:00"
}
```

The tenant and requester are derived from the authenticated session. Amounts are Decimal strings at four-decimal precision. Currency and channel are derived/checked against the original confirmed payment. Request terms are immutable.

## Approve or reject

`POST /operator/refund-approval-requests/{request_id}/decision`

```json
{ "decision": "approve", "reason": "Payout evidence reviewed and amount verified" }
```

Use `decision: "reject"` to reject. A reason of 3 to 500 characters is mandatory. Approval is restricted to the dedicated permission and recent MFA. A request can be decided once. Pending requests expire automatically for reservation purposes after their expiry timestamp; an attempted decision after expiry records the expired state.

## Record the already-paid refund

The existing `POST /operator/payments/{payment_id}/refunds/manual` route now requires `approval_request_id` in addition to the original refund fields. The request must be approved, unexpired, and match the payment, requester, amount, channel, external reference, reason and refund timestamp exactly. A direct call without a matching approval is rejected by a PostgreSQL trigger.

A successful response means the refund evidence and accounting journal were recorded, not that money was transferred.

## Credit reservation and concurrency

Available refundable credit is:

`confirmed payment - net allocations - recorded refunds - active refund reservations`

Pending and approved, unexpired requests reserve credit. Request creation, approval, refund recording and invoice allocation serialize on the payment row. PostgreSQL independently checks reservations and approved request terms before accepting a refund row. This prevents parallel requests or allocations from consuming the same credit.

## Read refund history

`GET /operator/payments/{payment_id}/refunds?limit=50&offset=0` returns bounded, newest-first recorded refund history. Approval request state and append-only decision events remain separate from the immutable financial refund record.

## Security and audit

- Tenant scope and actor identity are server-derived.
- Request creation requires billing write permission, origin validation and CSRF protection.
- Approval requires `billing:refund:approve`, origin validation, CSRF protection and MFA in the preceding ten minutes.
- Requester and approver must be different active tenant members.
- Idempotency keys bind the immutable request terms.
- PostgreSQL enforces approval matching, expiry, one-time state transitions, tenant/payment binding and append-only decision events.
- Every request, decision and recording action emits an operator audit event.
- Refund and approval event histories cannot be updated or deleted.

## Deliberate exclusions

- Initiating/scheduling external payouts or gateway refund APIs.
- Chargebacks and dispute handling.
- Credit/debit notes, tax, FX and statutory fiscal receipt treatment.
- Automated payout evidence ingestion.

## Acceptance and release gates

PostgreSQL integration tests must cover approval, rejection, self-approval denial, expiry, reservation against concurrent refund/allocation, exact-term matching, idempotent replay, tenant isolation and immutable history. CI is not a substitute for staging payout-process and accounting review.
