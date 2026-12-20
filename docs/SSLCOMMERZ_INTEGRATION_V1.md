# SSLCommerz v4 integration: implementation boundary

## Status

The provider-specific client, dedicated server-validated IPN route and authenticated
hosted-checkout endpoint are implemented. Hosted checkout uses platform-owned callback
URLs and a durable one-session-per-intent record. PostgreSQL integration coverage now
exercises checkout reservation, successful completion, idempotent retry, changed-contact
rejection and terminal-record immutability. The provider is not production-certified or
enabled for live merchant traffic.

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

## Hosted checkout API (implementation branch)

The operator endpoint is:

`POST /operator/payment-intents/{intent_id}/sslcommerz-checkout`

It requires the normal operator session, `billing:write` permission, origin validation
and CSRF protection. The request body contains exactly:

```json
{}
```

The request body must be an empty JSON object. The API loads the tenant-owned
subscriber contact profile and requires both email and phone verification timestamps
to be present. It decrypts the current profile using the dedicated subscriber-contact
KMS key, then supplies those values to SSLCommerz. Operators cannot override either
contact value in the checkout request. The durable checkout record stores only a
SHA-256 digest and the exact verified contact version, never plaintext contact PII.

The endpoint creates the checkout session from the server-owned intent amount,
currency, order reference and active tenant merchant credentials. It never accepts
amount, order ID, provider account, environment or callback URLs from the request.

### Durable retry and failure behavior

Migration `0047_payment_gateway_checkout_sessions_v1.sql` adds one durable checkout
record per tenant/payment intent. Migration `0050_sslcommerz_verified_contact_binding_v1.sql`
binds new records to the exact verified subscriber contact version. A short creation lease prevents concurrent requests
from creating multiple provider sessions. A successful provider response is stored
once with its credential version and repeated requests return the same hosted checkout URL.

If the provider request times out, the process crashes during the request, or the
response cannot be durably recorded, the session becomes (or expires into) `unknown`.
The API deliberately does not retry an uncertain provider create call because the
provider may already have created a session. Reconcile the transaction with SSLCommerz
before creating a new payment intent. If the subscriber changes either contact while
a checkout is still being created, the database moves that session to `unknown` and
the API will not return a checkout URL. Provider responses that cannot be confirmed
are treated as unknown, even if the response appears to be an error, because the
provider may have created a session before the response was lost or malformed.

### Platform callback configuration

Set `SSLCOMMERZ_PUBLIC_BASE_URL` to the public HTTPS origin/base path of this API.
It is the sole source for success, failure, cancellation and IPN callback URLs.
Tenant operators cannot override these destinations.

`SSLCOMMERZ_LIVE_ENABLED` defaults to `false`. Live credentials are rejected unless
this flag is explicitly set to `true`; do not enable it until official sandbox
certification, reconciliation and production readiness gates have been signed off.

Browser return routes only display that a return was received. They never confirm a
payment, change an intent or credit subscriber balance. Only the validated server IPN
can reach the verified-payment processor.

## Not yet implemented

- Official SSLCommerz sandbox merchant certification, live merchant onboarding and production enablement. The PostgreSQL IPN fixture test covers risk-level-0 posting, duplicate IPN, risk-level-1 hold, two-person review and controlled release.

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

1. Implement tenant-scoped subscriber contact profiles with encryption at rest,
   masked operator read responses, explicit verification state and an auditable
   verification workflow. Do not let an operator write a verification timestamp.
2. Extend PostgreSQL integration coverage through the dedicated SSLCommerz IPN,
   server-side Order Validation API response matching, risk-level-1 review and
   controlled release, duplicate notification handling and exactly-once ledger posting.
3. Obtain an authorized SSLCommerz sandbox merchant account and run the official
   certification scenarios. Record redacted request/response evidence and a
   reconciliation runbook.
4. Keep `SSLCOMMERZ_LIVE_ENABLED=false` until certification, operational readiness
   review and explicit production approval are complete.

## Official references

- [SSLCommerz v4 integration](https://developer.sslcommerz.com/doc/v4/)
- [SSLCommerz IPN callback guide](https://sandbox.sslcommerz.com/doc/v4/ipn.html)
- [SSLCommerz Order Validation API](https://sandbox-gw.sslcommerz.com/doc/v4/order-validation.html)



See [SSLCommerz Sandbox Certification and Reconciliation Runbook](SSLCOMMERZ_SANDBOX_CERTIFICATION_RUNBOOK.md) for the provider test matrix, redacted evidence requirements and production enablement gates.


## Production-boundary hardening

- Hosted checkout redirects are pinned to the exact merchant credential environment: sandbox credentials accept only `sandbox.sslcommerz.com`; live credentials accept only `securepay.sslcommerz.com`. Both require HTTPS and the default/443 port. A cross-environment or non-standard-port redirect is rejected before the URL is returned to the browser.
- The dedicated IPN route reads request bodies incrementally and stops at 32 KiB, including when the request has no trustworthy `Content-Length`. The operator checkout request is separately bounded to 1 KiB. This prevents oversized bodies from being fully buffered before the parser's own limits are applied.
- Keep the merchant environment explicit in the encrypted credential bundle. The live-mode feature flag is an additional release gate, not a substitute for sandbox/live endpoint separation.
- The runbook includes cross-environment redirect, unapproved host/port and oversized streamed IPN scenarios. Unknown checkout reconciliation must use the provider portal and the normal Order Validation API path; never manually settle or mutate an immutable checkout row.
