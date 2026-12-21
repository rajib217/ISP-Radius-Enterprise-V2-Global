# bKash Payment Reconciliation v1

## Provider adapter

The server-owned bKash adapter reconciles the durable Tokenized Checkout payment ID using the pinned Tokenized Checkout API client and the active merchant credential version for the exact tenant and gateway account. Browser returns, callback query strings and customer-supplied values are never settlement proof.

The adapter:

1. Loads the exact tenant payment intent, checkout session, active merchant account and credential version.
2. Decrypts merchant credentials through the payment-credential KMS context.
3. Obtains a short-lived access token through the encrypted shared token cache. PostgreSQL advisory-lock coordination serializes grant/refresh operations across workers.
4. Calls the authoritative Query Payment API using only the stored provider payment ID.
5. Treats Initiated/InProgress as retryable, Failed/Cancelled as non-settlement outcomes, and unknown status values as review-required.
6. For Completed only, validates exact payment ID, transaction ID, invoice/order reference, amount, BDT currency, sale intent, wallet verification status and provider execution timestamp.
7. Sends the resulting stable transaction event through the canonical process_verified_gateway_event processor. The canonical processor remains the only payment and journal posting boundary.
8. Marks the exact checkout session completed in the same database transaction after canonical confirmation.

Provider unavailability is retryable. Missing payment IDs remain unknown and cannot be queried until the durable session contains the provider identity. Conflicting evidence is routed to review. The worker itself never writes payment or journal rows.

## Worker registration

- Register bKash only with PAYMENT_RECONCILIATION_BKASH_ENABLED=true.
- Live credentials are rejected unless BKASH_LIVE_ENABLED=true; the default is false.
- KMS-backed credential decryption and the encrypted token cache are required.
- The adapter is registered by the immutable server-owned registry and only bKash jobs are leased by a bKash-only worker.

## Release gate

Automated unit and PostgreSQL integration tests validate query-result handling, exact checkout and intent binding, KMS credential decryption, encrypted token-cache handoff, canonical processor handoff, exactly-once payment posting under duplicate reconciliation, checkout completion and provider registration using controlled provider responses. Synthetic fixtures do not certify merchant interoperability. Official bKash merchant sandbox testing must exercise completed, pending, failed, timeout/lost-response, Execute/Query recovery, token refresh and credential rotation paths with redacted provider evidence. Finance, security and operations signoff is required before any live-mode approval. Live processing remains disabled by default.
