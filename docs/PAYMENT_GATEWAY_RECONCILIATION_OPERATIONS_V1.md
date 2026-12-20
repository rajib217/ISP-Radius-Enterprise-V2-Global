# Payment Gateway Reconciliation Operations v1

Status: design and acceptance contract. This document does not certify or enable any provider.

## Objective

Provide one operational recovery workflow for tenant-scoped payment intents across SSLCommerz, bKash Tokenized Checkout, Nagad and Stripe. Provider callbacks are not guaranteed to arrive exactly once or at all. Network timeouts can leave a provider-side transaction successful while the application has no definitive response. Operators therefore need a safe way to discover and resolve pending or ambiguous transactions without creating duplicate charges or posting duplicate ledger entries.

This milestone is deliberately separate from checkout creation, callback authentication and ledger posting. It must reuse the existing provider lifecycle contract and the canonical verified-event processor.

## Non-negotiable invariants

1. The payment intent is the source of truth for tenant, subscriber, provider, merchant account, order reference, amount, currency, expiry and environment.
2. Reconciliation is server initiated. A browser, operator request or callback cannot supply or override those immutable facts.
3. Provider adapters are server registered and bound to the exact tenant, merchant account, active credential version and sandbox/live environment.
4. A provider-side query may return confirmed, pending, failed, cancelled or unknown. Unknown is not failure and must never trigger a fresh checkout automatically.
5. Only a provider-reconciled canonical `VerifiedGatewayEvent` may enter `process_verified_gateway_event`. The reconciler never writes payments, credits or journals directly.
6. Repeated jobs, callbacks and operator retries must be idempotent. Existing event identity and transaction-reuse guards remain authoritative.
7. A mismatch in merchant account, order reference, amount, currency, environment, provider transaction identity or intent expiry goes to a durable review state. It must not be silently normalized.
8. Never persist raw callback bodies, access tokens, signing secrets, wallet credentials, card data, OTPs or provider authentication material. Logs and audit metadata contain identifiers and safe reason codes only.
9. No automatic live-mode enablement. Provider enablement remains subject to its own merchant onboarding, official sandbox evidence and explicit production approval.

## Reconciliation triggers

- Authenticated callback accepted but provider settlement query is pending or temporarily unavailable.
- Checkout creation outcome is unknown after a timeout or expired creation lease.
- Payment intent remains pending beyond its provider-specific expected callback window.
- Scheduled recovery sweep identifies stale pending intents.
- An authorized operator requests a one-time reconciliation for a tenant-owned intent.
- A provider settlement report or statement identifies a transaction that needs matching (statement import remains a separate capability).

A callback is a trigger, not proof of settlement. Browser success/failure return URLs are never settlement evidence.

## Durable job lifecycle

The implementation must add a PostgreSQL-backed reconciliation work queue with:

- Tenant and payment-intent binding enforced by composite foreign keys.
- Provider/account/environment and immutable intent identity snapshots for audit and safe routing.
- Unique idempotency key per intent and reconciliation reason/window, preventing duplicate enqueues.
- States: `queued`, `leased`, `retry_wait`, `completed`, `review_required`, `dead_letter`, and `cancelled`.
- Fenced leases with owner token, lease expiry and monotonically increasing generation. A worker may complete only the lease generation it acquired.
- Bounded attempts, exponential backoff with jitter, maximum retry age and explicit dead-letter reason codes.
- A bounded batch claim operation using row locking with skip-locked semantics.
- Append-only attempt history with timestamps, safe provider status, result category and correlation ID.
- Metrics for queue depth, oldest age, attempts, retry delay, provider outcome, review backlog and dead-letter count. Never label metrics with subscriber identifiers or raw provider transaction IDs.

A lease timeout means the work may be retried. It does not mean the provider transaction failed.

## Adapter contract extension

The existing lifecycle adapter exposes `reconcile_settlement` for an authenticated notification. Operations recovery also needs a query path that does not require a new callback:

- `query_settlement(credentials, intent)` must query using server-owned order/session/transaction identifiers.
- The result must distinguish confirmed, pending, failed, cancelled and unknown without inventing missing facts.
- A confirmed result must be normalized into the existing canonical verified event and pass `validate_reconciled_event`.
- Provider-specific lookup keys must be persisted only when necessary and must be treated as untrusted identifiers.
- The adapter must document whether query is read-only, its rate limits, consistency delay, timeout behavior and safe retry semantics.
- If a provider does not support authoritative lookup for an intent, the adapter must return an explicit unsupported/unknown outcome and route to manual review. It must not simulate a query by creating another checkout.

## Processing algorithm

1. Claim a bounded batch with a fenced lease.
2. Load the intent and merchant account using tenant-scoped joins. Confirm provider, account alias, environment, credential version and active status.
3. Decrypt credentials only for the duration of the provider call. Never return them to the queue or logs.
4. Query the provider using fixed server-owned endpoints and strict connect/read/total timeouts, TLS verification, redirect denial, response-size caps and SSRF-safe networking.
5. Validate exact order, amount, currency, merchant/account, environment, transaction identity and final provider status.
6. If pending or unknown, schedule bounded retry or manual review according to provider policy. Do not emit a verified event.
7. If confirmed, pass the canonical event to the existing payment processor inside the appropriate transaction boundary. Treat duplicate processing as an idempotent result, not a second settlement.
8. If failed/cancelled, update only the intent state through the existing guarded transition path. Never post a ledger entry.
9. On mismatch or invalid provider evidence, mark review required and emit an immutable audit event. Do not automatically release risk-held payments.
10. Record a sanitized attempt outcome and complete the fenced lease. A stale worker must be unable to overwrite a newer worker's result.

## Operator controls

The operator API must be tenant-scoped and permission protected:

- Read reconciliation state and sanitized attempt history.
- Request a reconciliation for one pending/unknown intent with idempotency protection.
- Retry a dead-letter item only after permission and recent MFA checks, preserving the original intent and provider transaction identity.
- Mark a case as reviewed with a reason and evidence reference. This action must not itself confirm or post a payment.
- Require dual control for any future manual settlement release. Existing risk-review and controlled-release flows remain mandatory and must not be bypassed.

No endpoint accepts amount, currency, tenant ID, provider account credentials, provider URLs or arbitrary query parameters from the browser.

## Provider policy matrix

| Provider | Authoritative recovery query | Required evidence |
|---|---|---|
| SSLCommerz | Order Validation API using the stored transaction/order identity | Exact store/account, transaction ID, amount, currency, status and risk level |
| bKash | Query Payment using the pinned onboarded Tokenized Checkout profile | Exact payment ID, merchant invoice, amount, currency and final transaction status |
| Stripe | Retrieve the server-created Checkout Session or PaymentIntent | Exact object ID, amount received, currency, metadata/order binding, account and livemode |
| Nagad | Only the query/verification method in the current official merchant guide | Official guide version and provider sandbox vectors; do not infer protocol details |

If the provider's authoritative query is unavailable or not implemented, the queue records unsupported/unknown and routes to manual review.

## Security and failure tests

Required automated coverage before implementation is complete:

- Cross-tenant intent and job IDs are indistinguishable from missing resources.
- Credential rotation or account disablement during a queued job fails closed.
- Sandbox/live environment mismatch is rejected.
- Duplicate enqueue, duplicate callback, duplicate query result and duplicate verified event cannot double-post.
- Worker crash before provider call, during provider call and after provider confirmation but before job completion recovers safely.
- Lease expiry and stale worker completion are fenced.
- Provider 429, 5xx, timeout, malformed JSON, duplicate JSON keys, oversized response and TLS failure are handled without false settlement.
- Pending and unknown remain distinct from failed.
- Amount, currency, order, merchant, transaction ID and provider status mismatches require review.
- Risk-level payments cannot be auto-confirmed or released through this workflow.
- Retry limits, maximum age, dead-letter and operator replay authorization are tested.
- No secret, token, raw callback body or sensitive customer data appears in logs, audit events or metrics.

## Operational rollout

1. Implement schema, repository and worker with all providers disabled.
2. Validate migrations and concurrency tests against PostgreSQL.
3. Add provider query implementations only after the provider PR and exact official API profile are available.
4. Run sandbox reconciliation scenarios including lost callback, delayed settlement, timeout-after-provider-success, duplicate callback and query rate limiting.
5. Review redacted evidence with finance, security and operations.
6. Enable one provider account in sandbox first. Live enablement requires separate explicit approval and must remain off by default.

## Out of scope

- External refunds and payouts.
- Recurring charges and saved payment methods.
- Automatic risk-review release.
- Bank statement ingestion or settlement-fee accounting.
- Cross-currency conversion.
- Guessing undocumented Nagad cryptography or callback/query behavior.
