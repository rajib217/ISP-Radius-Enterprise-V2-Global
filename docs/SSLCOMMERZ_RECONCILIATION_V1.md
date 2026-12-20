# SSLCommerz transaction-query reconciliation v1

## Status

A server-owned reconciliation adapter, strict Transaction Query API client, explicit
provider registry and guarded worker CLI are implemented. The worker can be started
for controlled staging verification when `PAYMENT_RECONCILIATION_SSLCOMMERZ_ENABLED=true`
and the payment credential KMS provider is available. PostgreSQL concurrency/integration
validation and official SSLCommerz sandbox certification remain outstanding. Live
merchant approval has not been completed.

## Provider query protocol

The adapter uses the official SSLCommerz v4 Transaction Query API:

- Sandbox: `https://sandbox.sslcommerz.com/validator/api/merchantTransIDvalidationAPI.php`
- Live: `https://securepay.sslcommerz.com/validator/api/merchantTransIDvalidationAPI.php`
- Method: GET
- Lookup key: the server-owned payment intent `provider_order_reference` (`tran_id`).

The client sends the active merchant store credentials, fixed provider host, the
server-owned transaction ID, and JSON response format. It requires
`APIConnect=DONE`, a bounded and internally consistent `no_of_trans_found`, exact
transaction-ID matches, and documented statuses only. A missing transaction remains
unknown and is retried. More than one matching transaction is routed to manual review.

## Confirmation requirements

A query response with `VALID` or `VALIDATED` is not sufficient to post a payment.
The adapter takes the returned `val_id` and performs the existing SSLCommerz Order
Validation API request. It then checks the returned validation ID and transaction ID
again and passes only normalized provider facts to the existing payment boundary.

For `risk_level=0`, the adapter constructs a canonical
`VerifiedGatewayEvent` and calls `process_verified_gateway_event`. That processor
checks the exact tenant, provider, merchant account, order reference, amount, currency,
intent validity window, duplicate transaction identity and existing risk-review state
before any ledger posting.

For `risk_level=1`, the adapter persists immutable risk evidence with
`record_gateway_risk_review` and returns `review_required`. It never posts a payment
or bypasses the existing two-person release workflow. Unknown risk levels and
ambiguous provider evidence also require review.

`PENDING` remains retryable. `FAILED` is terminal for automatic reconciliation and
is sent to the review queue; the adapter does not silently mutate the payment intent
or ledger. Provider unavailability is retryable. Unknown/missing records are retried
with the bounded queue policy.

## Tenant and credential isolation

The job's tenant, intent and account identifiers are resolved against the exact
tenant-owned payment intent and active SSLCommerz merchant credential row. Credentials
are decrypted only for that exact tenant/provider/account/version using the payment
credential KMS context. No credentials or provider response bodies are logged or
persisted. The adapter does not accept merchant credentials, order references,
amounts, callback URLs, API origins or provider module paths from a tenant request.

Live credentials remain blocked unless `SSLCOMMERZ_LIVE_ENABLED=true`. The repository
default remains false. Do not enable this flag until official sandbox certification,
merchant onboarding, redacted evidence, operations/security/finance signoff and
explicit production approval are complete.

## Worker activation boundary

This adapter is injectable into `PaymentReconciliationWorker`, but the worker entry
point remains fail-closed until a server-owned multi-provider registry and provider
filtering are wired. Do not start a generic queue consumer with only this SSLCommerz
adapter registered: Stripe and bKash jobs must never be leased and marked unsupported
by an SSLCommerz-only worker. Provider-specific adapter selection must happen before
leasing work, or the queue lease query must filter by the registered provider set.

## Validation still required

- Unit tests for Transaction Query response parsing and adapter safety.
- PostgreSQL integration tests for enqueue, lease, query, canonical payment event,
  risk-level-1 hold, duplicate reconciliation, tenant isolation and lease fencing.
- Official sandbox merchant execution with provider-side evidence and recovery tests.
- Operational alerting for pending age, dead-letter jobs, repeated provider errors
  and risk-review backlog.
- Explicit production approval. Live processing remains disabled.

## Official reference

- [SSLCommerz v4 developer documentation](https://developer.sslcommerz.com/doc/v4/)
- [SSLCommerz Transaction Query API](https://developer.sslcommerz.com/docs.html)
