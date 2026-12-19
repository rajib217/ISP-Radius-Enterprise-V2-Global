# Payment Gateway Risk Review Operator API v1

This API exposes the durable risk-review queue created by migration 0044. Review requests and decisions do not post payments or credit subscriber balances. A separately authorized release action is available only after a review is cleared.

## Authorization and session security

- Routes are tenant-scoped from the authenticated operator session. Clients cannot supply a tenant identifier.
- Queue and detail reads require `billing:gateway:risk_review`.
- Review requests, decisions and release additionally require a recent MFA ceremony within 10 minutes, the configured Origin check, and the operator CSRF token.
- The permission is granted to owner, admin, and billing roles. The owner role retains its existing wildcard permissions.
- Every state-changing action writes an append-only tenant-scoped `operator_audit_events` record in the same database transaction.
- The database trigger remains the final authority for allowed state transitions, distinct requester/reviewer requirement, immutable provider evidence and one-time payment release matching.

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


### `POST /operator/payment-gateway-risk-reviews/{review_id}/release`

Requires the same tenant permission, Origin, CSRF and recent MFA checks as review decisions. No client-supplied payment facts are accepted. The server loads the immutable provider evidence from the review and invokes the existing verified-payment processor. Only a `cleared` review can be released. The response contains the resulting payment ID and payment number; repeated requests return the same payment with `duplicate: true`.

Migration 0046 adds a one-time release timestamp and payment reference. The database trigger verifies that the linked payment is a gateway payment for the same tenant, provider, merchant account, intent, external transaction, amount and currency. Rejected reviews cannot be released, and a released review cannot be changed or released again.

## State and accounting boundary

`pending -> approval_pending -> cleared|rejected`

A cleared review is not a payment confirmation. It does not change payment intent status, create a payment, post a ledger entry, or credit subscriber balance. Release is a separate action and is the only path that may post the reviewed transaction. It invokes the existing verified-payment processor with a deterministic review-scoped event ID and the exact immutable amount, currency, order, transaction ID, provider timestamp and payload digest. The processor locks the payment intent and review, rejects ordinary webhook posting when a risk review exists, and permits release only for the matching cleared review. The payment, intent confirmation, release marker and gateway event are committed atomically. Repeated release requests are idempotent.

## Remaining work

- Migration 0045 extends the durable notification outbox with review-requested, cleared and rejected event types. Request actions notify active owner/admin/billing reviewers other than the requester; decisions notify the original requester. Notifications are deduplicated per review, event and recipient, and are delivered by the existing leased SMTP worker with bounded retries and dead-letter handling.
- Notifications contain only the risk-review identifier, never raw provider payloads, credentials or payment secrets.
- SSLCommerz-specific form IPN and mandatory server-side Order Validation API intake are implemented on the active branch. Risk level 1 is stored in this review queue; risk level 0 uses the existing verified-payment processor. Hosted checkout creation, subscriber contact data and official sandbox certification remain open.
- Do not enable SSLCommerz until provider onboarding and certification are complete.
