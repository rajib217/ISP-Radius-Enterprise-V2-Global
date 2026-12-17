# Payment Gateway Lifecycle Contract v1

Status: shared backend contract implemented. This is not a provider adapter and does not certify SSLCommerz, bKash, Nagad or Stripe.

## Why the lifecycle is split

The provider integrations do not share one webhook-signature protocol. Some send form-encoded IPNs that require a separate validation API, some require an execute/query call after a browser callback, and Stripe signs the exact raw webhook body. A single mandatory signature-header verifier cannot model all of these safely.

The shared lifecycle therefore separates:

1. **Checkout creation** from a server-owned payment intent.
2. **Notification authentication** using the provider's actual callback format and cryptographic rules.
3. **Settlement reconciliation** using provider-side validation/execute/query APIs where required.
4. **Canonical event processing** through the existing `VerifiedGatewayEvent` and payment processor, which remains the only ledger posting boundary.

## Contract types

Implemented in `src/isp_radius/billing/payment_gateway_lifecycle.py`:

- `GatewayPaymentIntent`: immutable server-owned tenant, provider, account alias, order reference, Decimal amount, currency, expiry and sandbox/live environment.
- `GatewayCheckoutSession`: provider session ID and HTTPS redirect URL only. It rejects non-HTTPS URLs and userinfo credentials.
- `GatewayNotification`: bounded ephemeral raw body plus content type, headers and query metadata. Raw bodies must not be persisted or logged.
- `AuthenticatedGatewayNotification`: bounded provider event/order/transaction facts after provider-specific authentication.
- `PaymentGatewayLifecycleAdapter`: checkout, notification authentication and settlement reconciliation methods.
- `PaymentGatewayLifecycleAdapterFactory`: server-owned factory bound to decrypted tenant/account credential versions and explicit environment.
- `validate_reconciled_event`: fail-closed exact comparison of provider order reference, amount and currency against the immutable intent.

A reconciliation operation returns no canonical event while the provider status is pending or unknown. It may return a `VerifiedGatewayEvent` only after the provider's required server-side settlement checks have completed. The caller must still pass that event to the existing tenant/account-scoped processor, which checks intent expiry, event identity and transaction reuse.

## Provider mapping

- SSLCommerz: IPN/form callback authentication and server-side Order Validation API belong in the adapter's reconciliation path. A browser return or IPN alone is not settlement proof. Risk-level transactions remain held for review.
- bKash: authenticate the callback according to the pinned API profile, then execute/query the payment server-to-server before returning a confirmed event.
- Nagad: implement cryptography and callback verification only from the current official merchant guide and sandbox vectors.
- Stripe: verify the exact raw body with the official webhook signing scheme, then reconcile the referenced payment object and internal intent.

## Security constraints

- Adapter implementations are server-owned. Tenant credentials are data only and remain in the existing KMS-encrypted credential store.
- Never trust browser callback fields for tenant, amount, currency, order, merchant account or environment.
- Never return provider secrets, tokens or private key material in checkout results.
- Use fixed, server-owned provider endpoints per environment. Do not allow tenant-provided arbitrary URLs.
- Provider timeouts and unknown outcomes remain pending/unknown and must be reconciled. Do not guess success/failure.
- The lifecycle adapter does not write payments, journal entries or ledger records.
- Each concrete provider PR must add official-version references, deterministic sanitized vectors, failure/retry/idempotency tests, tenant/account isolation tests and sandbox evidence.

## Current limitation

The lifecycle contract is implemented and unit-tested, but the current webhook route still uses the older verifier interface and requires generic signature/timestamp headers. No provider-specific checkout route, adapter registry wiring or live/sandbox interoperability is included in this contract milestone. Those are explicit follow-on implementation tasks; do not enable a provider based on this contract alone.
