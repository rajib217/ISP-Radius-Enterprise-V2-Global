# SSLCommerz v4 integration: implementation boundary

## Status

The first provider-specific client foundation is implemented in
`src/isp_radius/billing/sslcommerz.py`. It is not yet registered, enabled, or
production-certified. It does not post payments or write ledger entries.

## Provider protocol

The implementation follows the official SSLCommerz v4 hosted-checkout flow:

1. The server creates a checkout session using the merchant's store ID/password.
2. The customer is redirected only to the trusted SSLCommerz hosted checkout URL.
3. SSLCommerz sends an IPN form POST to the configured listener.
4. The server calls the Order Validation API using the received `val_id`.
5. The server reconciles the validated order reference, amount, currency, transaction
   identity, account binding and payment-intent expiry before a canonical event can
   reach the existing ledger boundary.

Browser success/fail/cancel returns are navigation signals, not settlement evidence.

## Implemented in this milestone

- Fixed sandbox/live API origins. Tenant input cannot supply a provider API URL.
- TLS verification remains enabled through the standard Python HTTPS stack.
- Bounded timeout and response body, and redirects are not followed.
- Strict JSON object parsing rejects duplicate keys.
- IPN form parsing rejects malformed input, duplicate fields and oversized bodies.
- Hosted checkout validates the transaction ID, BDT amount range/precision, callback
  URLs, customer fields and returned hosted-checkout hostname.
- Validation API response must be `VALID` or `VALIDATED`, match the IPN validation
  ID and transaction ID, provide a bounded bank transaction ID, and report BDT.
- `risk_level=1` is preserved explicitly. It must never be treated as safe or
  automatically confirmed.

## Not yet implemented

- Lifecycle API routes for creating a checkout and receiving SSLCommerz IPN.
- Resolving the immutable payment intent by tenant, provider, merchant account and
  provider order reference before validation/reconciliation.
- Durable risk-review state and operator review workflow. Until that exists,
  `risk_level=1` must remain uncredited and must not be converted into a confirmed
  payment.
- A complete customer-profile input contract for the operator checkout API.
- Registration in the active provider factory, production enablement, merchant
  sandbox certification and live merchant onboarding.

These are deliberate release gates. The current generic webhook endpoint requires
signature/timestamp headers and is not compatible with SSLCommerz IPN form callbacks.
Do not route SSLCommerz notifications through that legacy endpoint.

## Required next implementation steps

1. Add a tenant-scoped payment-intent lookup by provider/account/order reference.
2. Add a lifecycle checkout route that loads the server-owned intent and KMS-backed
   merchant credentials, then calls the client using trusted platform callback URLs.
3. Add an SSLCommerz-specific IPN route. Parse bounded form data, resolve the exact
   active merchant account, call Order Validation API, and compare every validated
   fact against the locked intent.
4. Add a durable risk-review outcome before processing any risky validated payment.
5. Map only safe, exact, validated outcomes to `VerifiedGatewayEvent`, then call
   `process_verified_gateway_event` inside the existing transaction.
6. Add PostgreSQL integration tests for tenant/account isolation, mismatched order,
   amount/currency mismatch, expiry, event/transaction reuse, duplicate IPN,
   validation outage, and risk review.
7. Obtain and test against an SSLCommerz sandbox merchant account before certification.

## Official references

- [SSLCommerz v4 integration](https://developer.sslcommerz.com/doc/v4/)
- [SSLCommerz IPN callback guide](https://sandbox.sslcommerz.com/doc/v4/ipn.html)
- [SSLCommerz Order Validation API](https://sandbox-gw.sslcommerz.com/doc/v4/order-validation.html)

