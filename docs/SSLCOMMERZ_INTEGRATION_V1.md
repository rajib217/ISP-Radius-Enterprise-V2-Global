# SSLCommerz v4 integration: implementation boundary

## Status

The provider-specific client foundation is implemented in
`src/isp_radius/billing/sslcommerz.py`; the dedicated IPN route and durable risk-level-1
review intake are implemented on the active branch. The provider is not production-
certified or enabled for live merchant traffic.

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
- `risk_level=1` is persisted as immutable risk-review evidence and returns HTTP 202;
  it never confirms a payment or credits a subscriber.
- `risk_level=0` is mapped to a canonical `VerifiedGatewayEvent` and processed only
  through the existing verified-payment processor.
- Naive SSLCommerz `tran_date` values in the documented `YYYY-MM-DD HH:MM:SS` form
  are interpreted as Bangladesh time (`Asia/Dhaka`) and normalized to UTC; explicit
  offsets are honored, and other naive formats are rejected.
- IPN requests are bounded, rate-limited, form-only, and resolved to the active
  server-owned merchant account before KMS decryption and Order Validation API use.

## Not yet implemented

- Lifecycle API route for creating a hosted checkout session from a server-owned intent.
- Subscriber contact fields or a trusted customer-data contract for SSLCommerz checkout.
- Server-controlled public callback base URL configuration for success/fail/cancel/IPN URLs.
- PostgreSQL integration tests using a real validation response fixture and full risk-review lifecycle.
- Official SSLCommerz sandbox merchant certification, live merchant onboarding and production enablement.

The dedicated callback is `POST /webhooks/payments/sslcommerz/{account_key}`. It is
separate from the generic signature/timestamp webhook because SSLCommerz uses a form
IPN followed by mandatory server-side Order Validation API verification. Do not route
SSLCommerz notifications through the generic endpoint. Do not enable live traffic
until checkout creation, official sandbox certification and operational reconciliation
are complete.

## Current IPN processing sequence

1. Enforce source/account rate limits, form content type and bounded form parsing.
2. Resolve the active `sslcommerz` merchant account by account key and decrypt only
   its active KMS-backed credential version.
3. Call SSLCommerz Order Validation API using the IPN `val_id`; never trust the
   browser return or IPN fields as settlement evidence.
4. Match the validation response to the IPN validation/order identifiers and
   normalize the provider transaction timestamp.
5. For risk level 1, lock and match the pending payment intent, then persist only
   normalized immutable evidence and its SHA-256 digest in the risk-review queue.
6. For risk level 0, build a canonical event from the validated facts and call the
   existing verified-payment processor. That processor also blocks any event that
   could bypass an existing risk-review row.
7. Never store raw IPN bodies, store passwords, or KMS plaintext keys.

## Required next implementation steps

1. Add a checkout route that loads the server-owned intent and KMS-backed merchant
   credentials, then calls the client using trusted platform callback URLs.
2. Add subscriber contact information or a validated customer-data input contract
   for the hosted checkout request.
3. Add PostgreSQL integration tests for tenant/account isolation, mismatched order,
   amount/currency mismatch, expiry, validation ID/transaction reuse, duplicate IPN,
   provider outage, risk-level-1 review creation and risk-level-0 posting.
4. Obtain and test against an SSLCommerz sandbox merchant account before certification.

## Official references

- [SSLCommerz v4 integration](https://developer.sslcommerz.com/doc/v4/)
- [SSLCommerz IPN callback guide](https://sandbox.sslcommerz.com/doc/v4/ipn.html)
- [SSLCommerz Order Validation API](https://sandbox-gw.sslcommerz.com/doc/v4/order-validation.html)

