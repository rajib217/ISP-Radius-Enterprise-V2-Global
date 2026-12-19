# Stripe Integration v1

Status: Stripe provider client, deterministic adapter tests, durable checkout persistence and verified-contact binding are implemented on the Stripe rollout branch. The operator API, public webhook-to-ledger orchestration, PostgreSQL end-to-end settlement tests and sandbox certification remain outstanding. Stripe is not production-supported by this milestone.

## Implemented foundation

- `StripeCredentials` binds a Stripe test/live secret-key mode to the configured sandbox/live environment and validates the webhook signing secret shape.
- Checkout Session creation uses the fixed Stripe API host, HTTPS platform callback URLs, server-owned intent amount/currency/order/tenant metadata, and a stable per-intent idempotency key.
- Currency minor-unit conversion handles zero-, two- and three-decimal currencies and rejects precision loss and oversized amounts.
- Stripe webhook signatures are verified against the exact raw request bytes using the signed `t.payload` scheme, HMAC-SHA256, constant-time comparison, a bounded timestamp tolerance and support for multiple `v1` signatures during secret rotation.
- Duplicate JSON keys, malformed event identity, oversized payloads, invalid signatures and stale timestamps fail closed.
- Settlement reconciliation retrieves the Checkout Session and its PaymentIntent from Stripe. It requires completed/paid status, exact order reference, tenant and payment-intent metadata, amount, currency and live-mode agreement before returning a canonical `VerifiedGatewayEvent`.
- Pending, unpaid, unrelated or mismatched events do not produce a confirmed event. The adapter never writes payments or ledger entries.

## Credential contract

Store exactly these fields in the existing tenant/provider/account KMS-encrypted credential bundle:

- `secret_key`: Stripe restricted or secret API key for the selected mode.
- `webhook_signing_secret`: endpoint-specific Stripe webhook signing secret.
- `environment`: `sandbox` or `live`.

Never expose decrypted values in API responses, logs, audit metadata or browser code. Use a restricted Stripe key with only the API permissions required by checkout creation and PaymentIntent/Checkout Session retrieval.

## Remaining implementation gates

1. Implemented: migration `0051_stripe_checkout_sessions_v1.sql` and `stripe_checkout_repository.py` provide one tenant-bound session per intent, active credential binding, verified contact-version binding, a creation lease, immutable terminal state, safe idempotent retries and terminal `unknown` handling.
2. Add an MFA/CSRF/Origin-protected operator checkout endpoint. Load pending payment intent and verified subscriber contact details from server-owned records; do not accept amount, currency, order, tenant, environment, callback URLs or contact overrides from the request.
3. Add the public Stripe webhook route. Resolve `(stripe, account_key)` to the active tenant credential version, verify the exact raw body before parsing business facts, enforce bounded request size and rate limits, and reject inactive accounts.
4. Retrieve and reconcile the provider objects, then pass only the canonical event to `process_verified_gateway_event` inside the existing database transaction. Never create a parallel ledger path.
5. Add PostgreSQL end-to-end tests for tenant/account isolation, duplicate event and transaction handling, wrong amount/currency/metadata, replay, key rotation, uncertain checkout creation and exactly-one payment posting.
6. Run Stripe test-mode scenarios with an authorized test account and Stripe CLI/webhook forwarding. Capture redacted evidence and reconciliation results.
7. Keep live mode disabled until sandbox evidence, operations monitoring, reconciliation and explicit production approval are complete.

## Safety boundary

No real Stripe credentials or customer data belong in tests. Use deterministic signatures and sanitized fixtures. Do not enable live Stripe processing based only on this client foundation.