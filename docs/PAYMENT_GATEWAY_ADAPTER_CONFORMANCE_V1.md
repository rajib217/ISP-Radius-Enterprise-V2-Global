# Payment Gateway Adapter Conformance v1

Status: provider-neutral contract and automated canonical-event validation. No live gateway is certified by this document.

## Adapter boundary

A provider adapter implements `PaymentGatewayVerifier.verify_and_parse` and receives the exact webhook body bytes plus the provider-specific signature and timestamp headers. It must:

1. Verify the signature using the provider's current official signing specification and the exact bytes received. Do not parse and re-serialize JSON before signature verification.
2. Authenticate the timestamp using the documented signing scheme, parse it strictly, and enforce a bounded replay window. A timestamp supplied in an unsigned header is not proof of freshness.
3. Reject missing, malformed, duplicated or ambiguous security-sensitive fields. Reject duplicate JSON object keys if the provider signs JSON and parser behavior could otherwise be ambiguous.
4. Compare signatures in constant time where the provider scheme uses a shared-secret MAC. Keep secrets in the server-side secret manager/configuration, never source control or browser code.
5. Return a `VerifiedGatewayEvent` only after authenticity checks succeed. Map provider-specific statuses explicitly; do not treat generic `success` text as confirmation without a documented provider mapping.
6. Preserve the provider event timestamp as timezone-aware data and calculate the SHA-256 digest from the exact raw body bytes.
7. Raise `PaymentVerificationError` for authenticity, timestamp, replay and payload failures. Never log secrets, signature values, full payment payloads or raw bodies.

## Canonical event requirements

The shared event validates bounded, non-empty, trimmed event/order/transaction identifiers, one of the canonical statuses (`pending`, `confirmed`, `failed`, `cancelled`), a finite positive Decimal amount, uppercase three-letter currency, timezone-aware occurrence time and a lowercase 64-character SHA-256 body digest.

The payment processor independently checks the event against the server-created intent: tenant binding, provider, exact gateway account alias, order reference, exact amount/currency, expiry, event identity and account-scoped transaction reuse. Signature validity alone never authorizes a ledger posting.

## Required adapter test vectors

Every concrete adapter PR must include deterministic, sanitized fixtures for:

- valid signature and valid timestamp;
- altered body, altered signature and missing signature;
- malformed and out-of-window timestamps;
- replay of a previously accepted signed request;
- malformed JSON, duplicate keys and missing required fields;
- unknown status, invalid amount/currency and invalid identifiers;
- provider event ID collision with a changed body;
- confirmed event with wrong order, amount or currency;
- repeated valid event and repeated transaction with a distinct event ID;
- provider sandbox success, failure, cancellation and pending callbacks.

Tests must prove that invalid authenticity/replay cases do not reach payment processing or create ledger entries. Do not use real customer data or production secrets in fixtures.

## Release evidence and support policy

A provider is not marked supported until its official signing documentation/version is recorded, the adapter test vectors pass, credential rotation and failure behavior are documented, and sandbox interoperability evidence is attached to the provider-specific implementation PR. Live production support additionally requires an operator-approved rollout and monitoring/reconciliation procedure.

Tenant-scoped account routing resolves `(provider, account_key)` to one immutable tenant binding and one active encrypted credential version. The account key is a public routing alias, not an authentication secret. Credential values are envelope-encrypted with AES-256-GCM using a fresh KMS-wrapped data key per version; authenticated data binds tenant, provider, account alias and version. Credential versions are append-only, rotation is atomic, and disabled accounts fail closed. A server-owned provider factory must create the verifier from the decrypted credential bundle. Never route a webhook to a tenant using an untrusted body field, and never log or return credential values.

No provider-specific adapter or sandbox result is claimed by this milestone.
