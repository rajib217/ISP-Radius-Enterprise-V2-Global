# Tenant-Scoped Payment Gateway Credentials v1

Status: implementation design for the provider-neutral credential-routing layer. This document does not certify or implement a concrete gateway adapter.

## Goals

- Permit multiple tenants to configure the same provider independently.
- Resolve every webhook to one server-owned tenant/provider/account binding before signature verification.
- Keep merchant credentials encrypted at rest and unavailable to browser clients, logs, audit metadata, and API responses.
- Support explicit credential versions and safe rotation without changing the identity of a provider account.
- Preserve the existing payment-intent checks and immutable ledger behavior.

## Routing identity

The webhook route will be:

`POST /webhooks/payments/{provider}/{account_key}`

`provider` is a lowercase server-supported provider slug. `account_key` is a public, opaque routing alias assigned when an account is provisioned. The pair must resolve to exactly one active server-side credential binding. Neither the request body nor query parameters may select a tenant, credential, or verifier.

The alias is not an authentication secret. Requests still require provider-specific signature verification, authenticated timestamps, and replay protection. Unknown and disabled bindings fail closed before payment processing.

## Persistence model

Use an append-only credential-version table with:

- immutable tenant, provider, and account-key identity;
- monotonically increasing credential version;
- AES-256-GCM ciphertext and 12-byte nonce;
- KMS-wrapped 256-bit data key and KMS key-version identifier;
- an account-level active-version pointer and creation timestamp;
- actor references for creation and rotation.

Enforce global uniqueness for `(provider, account_key)` and immutable version identity under the account's tenant. The account points to exactly one active version; older versions remain append-only history and cannot be selected by normal webhook resolution. A binding's tenant cannot change when rotating credentials. Credential material is never stored as plaintext JSON or copied into audit metadata.

## Encryption contract

Serialize the validated credential object as canonical UTF-8 JSON with deterministic key ordering and compact separators. Reject unknown credential field shapes, oversized values, and empty credential bundles. Encrypt using a fresh data key and nonce for every version.

Authenticated additional data must bind the ciphertext to the application, schema version, tenant ID, provider slug, account key, and credential version. Decryption with any changed identity field must fail authentication. The KMS encryption context must independently bind the data key to the payment-credential purpose and schema. Plaintext data keys and decrypted credentials exist only in process memory and must never be logged.

The payment credential KMS key is separate from the operator TOTP KMS context. Production startup must fail closed if the configured KMS provider/key is unavailable. No development fallback may silently persist plaintext.

## Runtime adapter boundary

A server-owned factory registry maps supported provider slugs to verifier factories. The factory receives a decrypted, validated credential bundle and immutable tenant/provider/account/version metadata, and returns a verifier implementing the existing canonical-event contract. Factories are registered by application code, never by tenant input.

Runtime resolution loads only active versions. Credential rotation must publish the new active version atomically; the previous version remains as immutable history and is not selected for new webhook requests. Requests already holding a resolved verifier may complete using that immutable version. A failed decrypt or factory construction produces a generic service-unavailable response and a sanitized operational error.

No provider is considered supported merely because it has a credential record or a registered factory. Provider-specific official signing documentation, deterministic test vectors, rotation tests, and sandbox evidence remain mandatory.

## Operator API and controls

Credential create, rotate, disable, and metadata-list operations are tenant-scoped and require the dedicated gateway-management permission, CSRF/origin checks, shared rate limits, and immutable audit events. The create/rotate request accepts credentials only over TLS and never echoes them. List responses expose provider, account alias, active version, state, and timestamps only. Raw credentials, ciphertext, wrapped keys, signatures, and webhook bodies are excluded from API responses and audit metadata.

Credential rotation requires a fresh version and must not overwrite historical ciphertext. Disable is a state transition, not a destructive delete. Re-enabling requires an explicit new version or approved operator workflow.

## Isolation and payment authorization

Every credential lookup is scoped by the exact provider/account pair and its server-owned tenant binding. Database constraints and service queries must prevent cross-tenant reads and reassignment. The webhook handler passes the resolved tenant ID to the existing payment processor. The processor continues to independently validate the server-created intent, provider, order reference, exact amount/currency, expiry, event identity, and transaction reuse. A valid signature alone never authorizes ledger posting.

## Operational requirements

- Configure a dedicated payment-gateway KMS key and least-privilege decrypt/encrypt permissions.
- Never expose credential material in exception text, traces, metrics labels, audit events, or support diagnostics.
- Rate-limit webhook requests by source and route identity without persisting raw credentials or payloads.
- Monitor unknown account aliases, signature failures, replay rejections, KMS failures, and rotation events using bounded-cardinality labels.
- Back up encrypted credential records and verify KMS key recovery before production rollout.
- Test tenant isolation, cross-tenant alias collisions, rotation concurrency, disabled bindings, KMS outages, tampered ciphertext/AAD, and verifier-factory failures against PostgreSQL.

## Explicit non-goals

- No concrete gateway provider is selected or certified.
- No checkout/session creation or payout/refund initiation is added.
- No credentials are accepted from webhook payloads or frontend JavaScript.
- No production readiness claim is made until implementation, CI, staging KMS validation, and provider-specific interoperability evidence are complete.
