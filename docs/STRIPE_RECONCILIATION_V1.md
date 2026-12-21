# Stripe Payment Reconciliation v1

## Provider adapter

The server-owned Stripe adapter reconciles a durable Stripe Checkout session using the active merchant credential version for the exact tenant and gateway account. It does not trust browser returns or webhook payloads as settlement proof.

For a created checkout session, the adapter queries:

1. The Stripe Checkout Session.
2. Its PaymentIntent.
3. The PaymentIntent's latest Charge.

The adapter requires exact session ID, completed/paid status, client reference, tenant and intent metadata, amount, currency, environment/livemode, successful PaymentIntent and successful paid Charge. The Charge creation timestamp supplies the canonical provider occurrence time. The stable PaymentIntent ID is the external transaction identifier so webhook and reconciliation paths converge on the same canonical payment idempotency key.

Unpaid, incomplete or not-yet-created sessions remain retryable. Provider unavailability is retryable. Conflicting provider identity or amount/currency evidence is routed to review. A confirmed event must pass process_verified_gateway_event; the adapter never writes payment or journal rows.

## Worker registration

- Enable the provider only with PAYMENT_RECONCILIATION_STRIPE_ENABLED=true.
- Live credentials are rejected unless STRIPE_LIVE_ENABLED=true; the default is false.
- KMS-backed credential decryption is required at worker startup.
- The adapter is registered by the immutable server-owned registry. It cannot consume another provider's jobs.

## Release gate

Automated unit and PostgreSQL tests validate parsing, exact session/intent/charge binding, idempotent canonical handoff and provider isolation. These fixtures do not certify Stripe merchant interoperability. Stripe direct onboarding is not available to Bangladesh-registered businesses. Only an eligible authorized merchant may complete provider-side test-mode certification, redacted evidence review and explicit finance/security/operations approval. Live processing remains disabled until all gates pass.
