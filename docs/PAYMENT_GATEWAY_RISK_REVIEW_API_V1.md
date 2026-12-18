# Payment Gateway Risk Review Operator API v1

This API exposes the durable risk-review queue created by migration 0044. It is an operator workflow only. It does not post payments, credit subscriber balances, or release transactions to the financial ledger.

## Authorization and session security

- Routes are tenant-scoped from the authenticated operator session. Clients cannot supply a tenant identifier.
- Queue and detail reads require `billing:gateway:risk_review`.
- Review requests and decisions additionally require a recent MFA ceremony within 10 minutes, the configured Origin check, and the operator CSRF token.
- The permission is granted to owner, admin, and billing roles. The owner role retains its existing wildcard permissions.
- Every state-changing action writes an append-only tenant-scoped `operator_audit_events` record in the same database transaction.
- The database trigger remains the final authority for the allowed state transitions and distinct requester/reviewer requirement.

## Endpoints

### `GET /operator/payment-gateway-risk-reviews`

Query parameters:
- `status`: optional `pending`, `approval_pending`, `cleared`, or `rejected`
- `limit`: 1-100, default 50
- `offset`: 0-1,000,000, default 0

Returns provider validation evidence metadata and review state. It never returns raw provider payloads or credentials.

### `GET /operator/payment-gateway-risk-reviews/{review_id}`

Returns one review in the authenticated tenant. Cross-tenant identifiers return 404.

### `POST /operator/payment-gateway-risk-reviews/{review_id}/request`

Requires Origin, CSRF, and recent MFA. Transitions `pending` to `approval_pending` and records the requesting operator. Repeated requests return 409.

### `POST /operator/payment-gateway-risk-reviews/{review_id}/decision`

Requires Origin, CSRF, and recent MFA. Body:

```json
{"decision":"cleared","reason":"Provider evidence independently checked"}
```

Decision must be `cleared` or `rejected`; reason must contain 1-500 characters. The requester cannot decide their own review. The database trigger independently enforces this rule. The response explicitly reports `ledger_posted: false`.

## State and accounting boundary

`pending -> approval_pending -> cleared|rejected`

A cleared review is not a payment confirmation. It does not change payment intent status, create a payment, post a ledger entry, or credit subscriber balance. Controlled release must be implemented as a separate, idempotent workflow that revalidates the exact immutable provider evidence and invokes the existing verified-payment processor.

## Remaining work

- Migration 0045 extends the durable notification outbox with review-requested, cleared and rejected event types. Request actions notify active owner/admin/billing reviewers other than the requester; decisions notify the original requester. Notifications are deduplicated per review, event and recipient, and are delivered by the existing leased SMTP worker with bounded retries and dead-letter handling.
- Notifications contain only the risk-review identifier, never raw provider payloads, credentials or payment secrets.
- Implement controlled ledger release after approval.
- Add SSLCommerz-specific IPN and validation integration and sandbox certification.
- Do not enable SSLCommerz until provider onboarding and certification are complete.
