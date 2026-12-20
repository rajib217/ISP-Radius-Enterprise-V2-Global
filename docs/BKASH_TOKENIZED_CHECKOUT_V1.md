# bKash Tokenized Checkout v1

Status: ported to the current mainline in PR #130 with migrations 0054 and 0055. This implementation is not an official merchant sandbox certification. This document pins the first adapter profile to the documented Tokenized Checkout v1.2.0-beta contract. It is not a claim of merchant certification. Before sandbox certification, compare every endpoint, field and callback behavior with the exact current merchant-onboarding pack issued to the account. Do not mix this profile with a different bKash API version.

## Product and flow

Use redirect-based Tokenized Checkout. bKash's current developer portal recommends Tokenized Checkout as the standard hosted payment flow and requires TLS 1.2 or higher. The customer enters wallet credentials only on bKash-hosted pages. The ISP platform must never collect or store wallet PINs or OTPs.

1. The authenticated operator creates checkout for a pending, tenant-owned BDT payment intent.
2. The server resolves the active tenant merchant credential version and verified subscriber contact profile. No amount, currency, invoice, tenant, callback URL or payer reference is accepted from the browser.
3. The server obtains a short-lived access token using the merchant account's server-side credentials, then calls Create Payment with mode `0011`, intent `sale`, BDT amount, internal order reference as `payerReference` and `merchantInvoiceNumber`, and a platform-owned HTTPS callback URL.
4. Validate the returned payment ID and hosted checkout URL before storing the session and returning the redirect URL.
5. bKash redirects the browser to the callback URL with a payment identifier and status. Treat all callback query fields as untrusted navigation hints. The callback is not a signed webhook and is never settlement evidence.
6. Only when the callback indicates success, call Execute Payment server-to-server. If Execute times out or its response is ambiguous, call Query Payment using the same stored payment ID. Never create another payment or mark the intent failed based only on a browser return.
7. A canonical confirmed event is emitted only after a provider response confirms `Completed` and exact payment ID, transaction ID, merchant invoice/order reference, amount, BDT currency and merchant account binding. Pass that event to the existing `process_verified_gateway_event` processor. No provider adapter writes ledger entries.

## Pinned API profile

The first implementation profile is `tokenized-v1.2.0-beta`. Expected operations from the published integration guide are:

| Operation | Path suffix | Purpose |
|---|---|---|
| Grant token | `/checkout/token/grant` | Obtain `id_token` and `refresh_token` |
| Refresh token | `/tokenized/checkout/token/refresh` | Refresh the access token |
| Create payment | `/tokenized/checkout/create` | Create hosted checkout |
| Execute payment | `/tokenized/checkout/execute` | Complete a customer-authorized payment |
| Query payment | `/tokenized/checkout/payment/status` | Reconcile the stored payment ID |

The profile uses the bKash sandbox service host and production service host supplied for Tokenized Checkout. Never accept a tenant-configured arbitrary API host. Production credentials and production base URLs are issued only through merchant onboarding.

Grant-token requests use the merchant username/password headers and app_key/app_secret body fields. Payment operations use the returned id_token as the Authorization header value and the app key in X-App-Key. Do not assume a generic HMAC callback signature: this redirect flow is authenticated by server-to-server Execute/Query reconciliation.

For direct merchant onboarding, `merchantAssociationInfo` is omitted. If bKash onboards the platform/account under its SI/Aggregator model, the server must include the merchant-specific TLV value supplied by bKash. The adapter accepts only the documented `MI`, `MW` and optional `RF` tags, validates lengths and requires exactly one of `MI` or `MW`. This value is stored in the encrypted server-side merchant credential bundle; it is never accepted from the browser. Do not invent merchant IDs or wallet numbers. The exact onboarding model and TLV values must be confirmed with bKash before sandbox certification.

The v1.2.0-beta documentation describes BDT only, sale intent and two decimal places. Reject other currencies and precision. The API's documented default request timeout is 30 seconds; use a bounded timeout no greater than 30 seconds and bounded response bodies.

## Token lifecycle and concurrency

- Access tokens expire (the published profile documents a default one-hour lifetime); refresh tokens have a bounded lifetime (the published profile documents up to 28 days).
- Never place access/refresh tokens in logs, audit metadata, browser responses or plaintext database columns.
- Use an encrypted tenant/account/credential-version-bound token cache with a fenced refresh lease. Do not let each API worker independently grant or refresh the same merchant account token concurrently.
- Refresh only with the refresh token belonging to the active merchant credential version. If refresh outcome is ambiguous, fail closed and reconcile token state; do not blindly rotate or overwrite a newer token.
- A merchant credential rotation invalidates the previous token cache and in-flight checkout sessions must be reconciled before any retry.

## Merchant credential bundle

Configure a tenant-owned gateway account with provider `bkash` using the existing operator payment-gateway account API. The encrypted credential object must contain:

- `app_key`
- `app_secret`
- `username`
- `password`
- `environment`: `sandbox` or `live`

For SI/Aggregator onboarding only, also include `merchant_association_info` with the exact TLV value issued by bKash. Do not include the API host or API version in tenant credentials; both are platform-pinned. The bundle is KMS envelope-encrypted and is never returned by the account API.

## Persistence and safety

- One durable bKash checkout session per payment intent, bound to tenant, active merchant account, credential version and verified subscriber contact version.
- Persist only the provider payment ID, validated hosted URL, minimal lifecycle state and non-sensitive evidence digest. Never persist raw callback bodies, wallet PIN, OTP, access token or refresh token in plaintext.
- Creation uses a bounded lease. If the provider may have created a payment but the application cannot safely persist the response, mark the checkout outcome `unknown`. Never blindly retry an unknown Create Payment call.
- Browser callbacks are rate-limited by source/account and must match the stored payment ID. They cannot choose tenant, intent, merchant account, amount or currency.
- Execute/Query network calls occur outside database transactions. The existing verified payment processor is the only ledger boundary.
- Live mode remains disabled by default until official sandbox certification, merchant reconciliation signoff and explicit production approval.

## Unknown Create Payment outcome runbook

A timeout, connection reset, malformed response or database failure can occur after bKash has created a payment. The checkout reservation is therefore changed to `unknown`, not automatically retried.

1. Preserve the payment intent, tenant/account key, credential version, session ID, internal invoice reference, amount/currency, request correlation ID and UTC time window.
2. If the provider payment ID was received, use the same active merchant account and Query Payment API to reconcile it. If the ID was not received, use the merchant's authorized bKash portal/support process to search the exact merchant invoice and time window.
3. Compare the merchant account, invoice/reference, amount, BDT currency, payment status and transaction ID. Do not infer success from a customer screenshot, browser callback or local log.
4. If an exact provider payment is found, attach the provider evidence to the existing session and reconcile through the verified payment processor. If no payment exists, obtain explicit provider-side confirmation before creating a new payment intent.
5. If multiple candidates exist or facts differ, keep the session unresolved and escalate to the merchant account owner. Never guess which payment belongs to the subscriber.
6. Record a redacted, append-only operational audit note. Do not include access/refresh tokens, app credentials, wallet numbers, OTPs, PINs or raw callback query strings.

An unknown checkout is never eligible for automatic Create Payment retry. A retry requires an independently authorized new payment intent after the old provider outcome is conclusively resolved.

## Certification checklist

- [ ] Confirm exact API version, base URLs, token endpoints, required headers, response fields, callback query fields and timeout policy against the merchant's current official onboarding pack.
- [ ] Exercise token grant, refresh, expiry and concurrent refresh under a real bKash sandbox merchant profile.
- [ ] Create a payment from an application-owned pending intent and verify the returned payment ID and checkout URL.
- [ ] Complete a successful sandbox payment; verify Execute response and an independent Query response against exact stored intent facts.
- [ ] Replay callback URLs and confirm idempotent behavior and exactly one payment/journal.
- [ ] Test forged success/failure/cancel callbacks, wrong payment IDs, amount/currency/invoice mismatches, wrong account, stale credential version, provider timeout and database failure after provider creation.
- [ ] Confirm an Execute timeout followed by Query=Completed settles once; Query=Initiated remains pending and does not create a new payment.
- [ ] Capture sanitized provider-side evidence. Exclude credentials, tokens, wallet numbers, OTPs, PINs and customer PII.
- [ ] Keep live mode disabled until operational reconciliation and explicit production approval.

## Scope exclusions

Refund API execution, recurring charges, saved agreements, auth/capture, payout/disbursement and the separate bKash Webhook/IPN product are not included in this hosted Tokenized Checkout milestone. They require separate provider-specific design and authorization.


## References

- bKash Developer Portal, Product Overview: https://developer.bka.sh/docs/product-overview (Tokenized Checkout recommendation, TLS 1.2+ requirement, sandbox and production onboarding flow).
- bKash SI/Aggregator Integration Guideline: https://s3-ap-southeast-1.amazonaws.com/developer.pay.bka.sh/bKash_SI_Aggregator_Guide.pdf (v1.2.0+ profile and merchant-association TLV requirements for SI/Aggregator accounts).

These references are design inputs, not a substitute for the current merchant-specific integration pack supplied during onboarding.
