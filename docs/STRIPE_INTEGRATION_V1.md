# Stripe Integration v1

Status: Stripe provider client, durable checkout persistence, verified-contact binding, operator checkout API, public signed webhook intake, deterministic tests and PostgreSQL webhook-to-ledger settlement tests are merged in PR #129. Migration 0053 follows the mainline reconciliation migration 0052. Negative PostgreSQL settlement cases cover amount, currency, order-reference and tenant mismatches; credential-version rotation is enforced and tested. Official eligible-merchant test-mode certification and production approval remain outstanding. Stripe live processing remains disabled.

## Implemented foundation

- `StripeCredentials` binds a Stripe test/live secret-key mode to the configured sandbox/live environment and validates the webhook signing secret shape.
- Checkout Session creation uses the fixed Stripe API host, HTTPS platform callback URLs, server-owned intent amount/currency/order/tenant metadata, and a stable per-intent idempotency key. The Stripe session expiry is pinned to the payment-intent expiry; intents must have at least 31 minutes and no more than 24 hours remaining, respecting Stripe's 30-minute minimum with a one-minute request-latency margin.
- Currency minor-unit conversion handles zero-, two- and three-decimal currencies and rejects precision loss and oversized amounts.
- Stripe webhook signatures are verified against the exact raw request bytes using the signed `t.payload` scheme, HMAC-SHA256, constant-time comparison, a bounded timestamp tolerance and support for multiple `v1` signatures during secret rotation.
- Duplicate JSON keys, malformed event identity, oversized payloads, invalid signatures and stale timestamps fail closed.
- Settlement reconciliation retrieves the Checkout Session and its PaymentIntent from Stripe. It requires completed/paid status, exact order reference, tenant and payment-intent metadata, amount, currency and live-mode agreement before returning a canonical `VerifiedGatewayEvent`.
- Pending, unpaid, unrelated or mismatched events do not produce a confirmed event. The adapter never writes payments or ledger entries.


## API contract

- `POST /operator/payment-intents/{intent_id}/stripe-checkout`: requires an authenticated operator with `billing:write`, an MFA-verified session, allowed Origin and CSRF token. The JSON body must be empty. The route loads the pending Stripe intent, active merchant credentials and verified subscriber contacts from tenant-owned records.
- `POST /webhooks/payments/stripe/{account_key}`: public provider callback. Requires `application/json` and the `Stripe-Signature` header. The route resolves the active tenant/account credential binding, verifies the exact raw body before interpreting event facts, then checks the stored checkout-session binding and retrieves the provider Checkout Session and PaymentIntent.
- `GET /payments/stripe/return/{outcome}`: browser navigation only. It never confirms payment.
- Only a canonical event returned by provider-object reconciliation is passed to the existing `process_verified_gateway_event` processor. The route does not write a parallel payment or ledger entry.
- Configure `STRIPE_PUBLIC_BASE_URL` as the platform-owned HTTPS callback origin. `STRIPE_LIVE_ENABLED` defaults to `false`; keep it false until certification and production approval.

## Merchant-country eligibility

Stripe's [official global availability list](https://stripe.com/global) does not currently list Bangladesh. A business registered only in Bangladesh should not plan to activate this integration as its direct Stripe merchant account. Production use requires a genuinely eligible business entity, bank and representative setup, and Stripe's own approval in a supported market. Do not misrepresent business location or use another entity's credentials. Until eligibility is verified, keep Stripe live mode disabled and treat the adapter as an optional integration for eligible merchants.

## Credential contract

Store exactly these fields in the existing tenant/provider/account KMS-encrypted credential bundle:

- `secret_key`: Stripe restricted or secret API key for the selected mode.
- `webhook_signing_secret`: endpoint-specific Stripe webhook signing secret.
- `environment`: `sandbox` or `live`.

Never expose decrypted values in API responses, logs, audit metadata or browser code. Use a restricted Stripe key with only the API permissions required by checkout creation and PaymentIntent/Checkout Session retrieval.

## Remaining implementation gates

1. Implemented: migration `0053_stripe_checkout_sessions_v1.sql` and `stripe_checkout_repository.py` provide one tenant-bound session per intent, active credential binding, verified contact-version binding, a creation lease, immutable terminal state, safe idempotent retries and terminal `unknown` handling.
2. Implemented: add an MFA/CSRF/Origin-protected operator checkout endpoint. Load pending payment intent and verified subscriber contact details from server-owned records; do not accept amount, currency, order, tenant, environment, callback URLs or contact overrides from the request.
3. Implemented: add the public account-scoped Stripe webhook route with raw-body signature verification and provider-object reconciliation. Resolve `(stripe, account_key)` to the active tenant credential version, verify the exact raw body before parsing business facts, enforce bounded request size and rate limits, and reject inactive accounts.
4. Implemented: retrieve and reconcile provider objects, then pass only the canonical event to `process_verified_gateway_event` inside the existing database transaction. No parallel ledger path is used.
5. Implemented: PostgreSQL end-to-end webhook tests verify signed delivery, provider/account/session binding, duplicate-event replay, duplicate transaction handling and exactly-one payment posting through the existing ledger processor.
6. Implemented: negative PostgreSQL settlement cases reject wrong amount, currency and order reference; cross-tenant metadata is rejected before provider reconciliation. Webhook intake also requires the checkout's persisted credential version to match the active merchant credential version.
7. Resolve terminal unknown checkout outcomes with an audited manual reconciliation workflow before allowing any retry.
8. Run Stripe test-mode scenarios with an authorized eligible test account and Stripe CLI/webhook forwarding. Capture redacted evidence and reconciliation results.
9. Keep live mode disabled until sandbox evidence, operations monitoring, reconciliation and explicit production approval are complete.

## Unknown checkout outcome reconciliation

A checkout row in `unknown` means the platform cannot prove whether Stripe created a Checkout Session. It is a deliberate stop state, not a transient error that an operator should clear manually.

1. Keep the payment intent and checkout row unchanged. Do not create a second intent for the same subscriber invoice or reuse the existing intent with a new idempotency key.
2. Use the Stripe Dashboard for the same merchant account and mode to search recent Checkout Sessions and payment activity. Match the immutable `intent_id`, `tenant_id`, order reference, amount, currency and creation window. Do not rely on customer name or email alone.
3. If exactly one matching session exists, verify its PaymentIntent and payment status directly with Stripe. Record the session ID, PaymentIntent ID, event IDs, observed status and operator evidence in the tenant audit trail. Do not mark it paid from a browser return or dashboard screenshot alone; settlement still requires the signed webhook plus server-side retrieval/reconciliation.
4. If no matching session exists, confirm with Stripe that no session or PaymentIntent was created. Do not retry the old request blindly. If the original payment-intent validity window has elapsed, leave it terminal and create a new payment intent only after the old one is conclusively expired and no payment exists.
5. If multiple candidates, a payment, a refund, a dispute or any mismatch is found, stop and escalate for provider-side reconciliation. Never delete the checkout record or edit its immutable binding.
6. Preserve redacted evidence and the final decision in an audited incident record. Never include API keys, webhook secrets, full customer contact details or card data.

Credential rotation is also fail-closed: an existing checkout session whose stored credential version differs from the active merchant credential version is rejected by webhook intake. Coordinate rotation with in-flight checkouts and reconcile those sessions before retiring the old endpoint configuration.

## Safety boundary

No real Stripe credentials or customer data belong in tests. Use deterministic signatures and sanitized fixtures. Do not enable live Stripe processing based only on this client foundation.

## Authorized Stripe test-mode interoperability procedure

This procedure is a release gate, not a substitute for CI. Run it only with a Stripe test account controlled by an eligible merchant and an isolated staging tenant. Never use live-mode credentials or real card details.

### Prerequisites

- A merchant account that is eligible to use Stripe and has test mode enabled.
- A staging deployment reachable by the Stripe CLI forwarding process, with the Stripe webhook route and a dedicated test merchant account binding configured.
- A pending test payment intent whose amount, currency, order reference and expiry are generated by the platform.
- A verified subscriber email and phone in the isolated test tenant.
- Stripe CLI installed and authenticated by the eligible account owner. Follow the official [Stripe CLI documentation](https://docs.stripe.com/stripe-cli) and [webhook testing guide](https://docs.stripe.com/webhooks).

### Run the real Checkout flow

1. Start the application in the isolated staging environment and confirm the configured Stripe account is in sandbox mode. Keep `STRIPE_LIVE_ENABLED=false`.
2. Start a Stripe CLI listener forwarding to the exact account-scoped route:
   ```sh
   stripe listen --forward-to https://STAGING_HOST/webhooks/payments/stripe/ACCOUNT_KEY
   ```
   For a local-only development server, use its reachable local URL and port instead. The CLI prints a temporary `whsec_` signing secret. Store it only in the staging secret manager for this test credential version. Do not commit it, paste it into chat, or confuse it with a Dashboard endpoint secret.
3. Create the operator checkout through the authenticated application API. Do not create a Checkout Session manually in Stripe, because the application must own and persist the exact intent/session binding.
4. Open the returned hosted Checkout URL and complete a test payment using a Stripe-documented test payment method/card from the official [testing guide](https://docs.stripe.com/testing). Use only Stripe test values.
5. Confirm the Stripe CLI reports delivery of the resulting Checkout event to the account-scoped webhook route. Confirm the application retrieves the Checkout Session and PaymentIntent from Stripe using the configured test API credential, checks the persisted intent/account/credential/contact binding and only then calls the canonical verified-payment processor.
6. Verify the database has exactly one payment and the expected balanced ledger posting for the intent. Verify the operator-facing payment state is derived from the ledger result, not from the browser return.
7. Resend the same genuine Stripe event using the Dashboard or CLI event-resend workflow. Confirm the replay is acknowledged idempotently and does not create another payment or ledger posting.
8. Capture redacted evidence: test account mode, Checkout Session ID, PaymentIntent ID, event ID, intent/order identifiers, amount/currency, webhook response, final payment/ledger identifiers and replay result. Exclude secrets, full contact data and card data.

### Negative and operational checks

- Verify an unsuccessful or unpaid Checkout Session does not create a payment.
- Verify a webhook with an invalid signature, stale timestamp, wrong account binding, retired credential version or mismatched provider object fails closed.
- Verify the browser success/cancel return alone never changes payment or ledger state.
- Verify the unknown-outcome runbook is followed for an ambiguous Checkout Session creation result. Do not blindly retry.
- Verify test credentials and the temporary CLI signing secret are removed or rotated after the exercise, and preserve only sanitized evidence.

Do not use `stripe trigger checkout.session.completed` as proof of successful settlement for an existing application intent. Trigger-generated fixtures are not necessarily the Checkout Session and PaymentIntent persisted by this application; this integration deliberately retrieves and reconciles those exact provider objects before ledger posting.

### Certification record

Record the tester, date, Stripe test account alias (not account secrets), staging release/commit, test scenario, event and provider object IDs, database payment/ledger IDs, replay result, negative-test results, outstanding issues and reviewer approval. Mark certification complete only after an eligible merchant has observed the complete real Checkout flow and replay behavior. Keep live mode disabled until separate production approval.
