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
{
  "customer_email": "subscriber@example.com",
  "customer_phone": "+8801700000000"
}
```

The subscriber's display name is read from the tenant-owned subscriber record. The
current subscriber schema does not contain email or phone fields, so the operator
must supply those two values from a trusted customer interaction. They are sent to
SSLCommerz but are not stored in application tables or audit metadata. The durable
checkout record stores only a SHA-256 digest of the normalized contact values so a
retry cannot silently change the customer data associated with an intent.

The endpoint creates the checkout session from the server-owned intent amount,
currency, order reference and active tenant merchant credentials. It never accepts
amount, order ID, provider account, environment or callback URLs from the request.

### Durable retry and failure behavior

Migration `0047_payment_gateway_checkout_sessions_v1.sql` adds one immutable checkout
record per tenant/payment intent. A short creation lease prevents concurrent requests
from creating multiple provider sessions. A successful provider response is stored
once with its credential version and repeated requests return the same hosted checkout URL.

If the provider request times out, the process crashes during the request, or the
response cannot be durably recorded, the session becomes (or expires into) `unknown`.
The API deliberately does not retry an uncertain provider create call because the
provider may already have created a session. Reconcile the transaction with SSLCommerz
before creating a new payment intent. Provider responses that cannot be confirmed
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

- Subscriber contact profile storage is now implemented in migration 0048 with tenant-bound AES-256-GCM/KMS encryption, masked operator responses and audit events. A genuine email/SMS challenge delivery and confirmation workflow is still outstanding. Until that workflow is complete, checkout continues to require operator-supplied email/phone and does not treat stored profile existence as verification.
- Subscriber contact challenge issuance and confirmation are now implemented with durable one-time challenges, KMS-encrypted delivery codes, HMAC digests, expiry/attempt limits, SMTP email delivery and a configurable HTTPS JSON SMS adapter. SMS requires a compatible provider configuration. Checkout integration that requires verified profile values remains outstanding; current checkout still accepts validated operator-supplied contact details.
- A full PostgreSQL end-to-end IPN lifecycle test using an SSLCommerz validation response fixture, including risk-level-1 review and controlled release.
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

