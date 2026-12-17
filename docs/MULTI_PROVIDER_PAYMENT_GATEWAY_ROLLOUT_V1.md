# Multi-Provider Payment Gateway Rollout v1

Status: implementation plan approved for four providers. No provider is certified by this document. Concrete adapters must be implemented and validated independently.

## Provider scope

The first supported-provider program covers:

1. **SSLCommerz** for Bangladesh card, bank and mobile-financial-service checkout.
2. **bKash Tokenized Checkout** for Bangladesh wallet checkout.
3. **Nagad Online Payment** for Bangladesh wallet checkout.
4. **Stripe** for international card and supported payment-method checkout.

Provider selection is per tenant-owned gateway account. A tenant may configure multiple merchant accounts for the same provider. Provider names and account aliases are server-side routing identifiers, never proof of authenticity.

## Architecture decision

The current generic webhook-verifier interface is not sufficient as the complete provider integration contract. The providers have materially different payment lifecycles:

- SSLCommerz uses server-side session initiation, asynchronous IPN, and a mandatory server-to-server Order Validation API. An IPN or browser return is not settlement evidence by itself.
- bKash Tokenized Checkout uses token grant/refresh, Create Payment, customer redirect, Execute Payment, and Query Payment. The customer callback is a signal to reconcile, not sufficient evidence to post a payment.
- Nagad's merchant integration guide and cryptographic parameters are supplied through merchant onboarding. Implement only against the merchant's current official guide and sandbox, not community SDK assumptions.
- Stripe uses API-created Checkout Sessions or PaymentIntents and raw-body webhook signature verification. Process only allowlisted payment events and reconcile the referenced server-created payment object before ledger posting.

The implementation must therefore separate three capabilities:

1. **Checkout client**: creates a provider-side payment session from a server-owned payment intent and returns only a safe redirect/action result.
2. **Notification authenticator**: validates provider notifications according to the provider's actual protocol. It must not assume every provider sends an HMAC timestamp header.
3. **Settlement reconciler**: performs provider API validation/query where required and returns a canonical verified event only after checking provider-side status and immutable order data.

The existing `VerifiedGatewayEvent` and account-scoped payment processor remain the final normalization and ledger boundary. No adapter may write ledger entries directly.

## Provider-specific implementation requirements

### SSLCommerz

- Use the tenant's Store ID and Store Password from the encrypted credential bundle.
- Create sessions server-to-server using the documented sandbox/live base URL selected by explicit account configuration.
- Persist the provider session key and merchant transaction/order reference against the existing payment intent without storing customer card data.
- Accept IPN and browser return as notification inputs only.
- Call the official Order Validation API over TLS with certificate verification enabled. Require the validated transaction to match the exact merchant transaction ID, amount, currency, store/account and expected successful status.
- Treat `risk_level = 1` as a manual-review/hold state. Do not post a successful payment automatically while risk review is unresolved.
- Make validation idempotent and tolerate repeated IPN delivery and temporary provider outages.

### bKash

- Implement the currently onboarded Tokenized Checkout API version as an explicit versioned profile. Do not silently mix v1.2.0-beta and v2 request/response shapes.
- Store app key, app secret, username and password only in the tenant's encrypted credential bundle.
- Implement token grant/refresh with concurrency-safe caching and provider-documented request timeouts.
- Create payment only from a server-owned intent. Validate returned payment ID and checkout URL before returning the redirect.
- On callback, execute or query the payment server-to-server. Confirm transaction status, amount, currency, merchant invoice number and payment ID against the original intent before emitting a confirmed event.
- Treat timeout/unknown responses as unknown and reconcile with Query Payment. Never convert network uncertainty into failure or success.
- Refund support is a separate capability and release gate.

### Nagad

- Obtain and pin the current official merchant API guide, API version, sandbox endpoints, callback contract, request/response encryption and signing rules, key format, key rotation process, IP registration requirements, and transaction-verification API from Nagad onboarding.
- Implement the documented initialize/create, redirect/callback and server-side verify/query lifecycle only after those materials are available.
- Keep merchant private keys and Nagad public keys in the encrypted credential bundle. Parse PEM/key material strictly and reject weak, malformed or mismatched keys.
- Verify cryptographic signatures and decrypt/encrypt exactly as the official guide specifies. Never copy cryptographic behavior from unofficial packages without matching official test vectors.
- Verify amount, currency, merchant ID, order reference and final provider status server-to-server before settlement.
- If official documentation or sandbox credentials are unavailable, keep the provider disabled and report it as integration-blocked, not supported.

### Stripe

- Use tenant-owned restricted API keys and endpoint signing secrets, with least-privilege permissions.
- Create Checkout Sessions or PaymentIntents server-side from the existing payment intent. Never accept amount, currency, tenant, or order identity from browser-controlled callback data.
- Verify the exact raw request body using Stripe's official webhook signature mechanism, including the signed timestamp tolerance.
- Allowlist only required event types, initially including the applicable successful and asynchronous success/failure events for the chosen checkout flow.
- Retrieve/reconcile the referenced provider object when required and confirm amount received, currency, livemode/environment, metadata/order binding and final status against the internal intent.
- Deduplicate by Stripe event ID and also guard against distinct events referring to the same underlying object.
- Process webhook work asynchronously where practical and return promptly after durable acceptance.

## Shared security and operational requirements

- Credentials remain envelope-encrypted with the existing tenant/provider/account/version KMS context. Never put secrets in source control, logs, audit metadata, API responses or browser bundles.
- Each provider account has an explicit environment (sandbox or live), API base URL allowlisted by server code, enabled capabilities and pinned API profile/version. Do not accept arbitrary tenant-supplied outbound URLs.
- Apply outbound HTTP connect/read timeouts, TLS certificate validation, response-size limits, redirect restrictions, DNS/IP protections against SSRF, and bounded retries only for safe/reconcilable operations.
- Use Decimal amounts and exact currency comparisons. Reject mismatched order, account, merchant, amount, currency, environment, status or expired intent.
- Keep unknown/pending states distinct from failed and confirmed. Provider timeouts must not cause duplicate checkout creation or false ledger postings.
- Store only minimal provider identifiers and sanitized response metadata required for reconciliation. Never store PAN, CVV, wallet PIN, OTP or customer authentication secrets.
- Provider API idempotency and local idempotency must be applied where the provider supports them.
- Provide reconciliation for missed callbacks, stuck pending intents, provider outages, duplicate notifications and manual risk review.
- External refunds, recurring charges, saved payment methods, payouts and settlement-bank reconciliation are not implicitly included in the first checkout release.

## Delivery sequence

1. Extend the internal contract to model checkout creation, notification authentication and server-side settlement reconciliation separately. Preserve the current verified-event processor as the only ledger entry point.
2. Implement SSLCommerz with official IPN + Order Validation API fixtures and sandbox evidence.
3. Implement Stripe with raw-body signature vectors, PaymentIntent/Checkout reconciliation and Stripe CLI or sandbox evidence.
4. Implement bKash with a pinned officially onboarded API profile, token lifecycle, execute/query reconciliation and sandbox evidence.
5. Implement Nagad after obtaining its current official merchant guide and sandbox access. Do not guess cryptographic details.
6. For each provider, add independent adapter tests, failure/retry tests, credential rotation tests, tenant/account isolation tests, operational runbook and release evidence. Update the frontend API contract only after backend routes and response shapes are stable.

## Official documentation and evidence

- SSLCommerz Developer Arena: https://developer.sslcommerz.com/index.html
- SSLCommerz integration documentation: https://developer.sslcommerz.com/docs.html
- SSLCommerz v4 technical documentation: https://developer.sslcommerz.com/doc/v4/
- bKash Developer Portal: https://developer.bka.sh/docs
- bKash Tokenized Checkout onboarding portal: https://pgw-integration.bkash.com/sign-up
- Stripe webhook signature and endpoint guidance: https://docs.stripe.com/webhooks
- Stripe webhook delivery and recovery guidance: https://docs.stripe.com/events/manage-webhook-endpoints
- Nagad: obtain the current merchant integration guide directly from Nagad during onboarding. Public search did not establish an authoritative, complete technical specification.

Provider docs can change. Record the exact documentation version/date and sandbox evidence in each implementation PR. Documentation links alone are not certification.
