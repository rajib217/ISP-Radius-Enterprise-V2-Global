# Payment API v1

Status: merged to `main` in PR #24. CI run #653 passed all required jobs, including 392 tests and Ruff. Provider-specific adapters and staging interoperability remain release gates.

## Accounting model

A confirmed payment is recorded as money received but is not automatically revenue or invoice settlement. At intake, the amount is customer credit until a separate allocation record applies it to an issued invoice.

The tenant must configure a `payment_posting_profiles` row for each currency and channel:
- Settlement account: active asset account (cash, bank or gateway clearing).
- Customer credit account: active liability account.

Confirmation posts one balanced journal in the same transaction:
- Debit settlement asset.
- Credit customer-credit liability.

If the posting profile is missing or invalid, confirmation fails closed and the payment/journal transaction rolls back. No allocation, revenue recognition, receipt or refund is implied.

## Manual payment

`POST /operator/payments/manual`

Required headers:
- `Idempotency-Key`: 8 to 128 characters.
- `X-CSRF-Token`: existing operator CSRF double-submit token.

Example:

```json
{
  "subscriber_id": "00000000-0000-4000-8000-000000000001",
  "amount": "1250.0000",
  "currency": "BDT",
  "channel": "bank_transfer",
  "reference": "BANK-REF-1001",
  "reason": "Verified customer bank transfer",
  "received_at": "2026-12-05T10:30:00+06:00",
  "payer_name": "Subscriber"
}
```

Allowed manual channels are `cash`, `bank_transfer` and `mobile_financial_service`. The operator must supply an explicit timezone-aware `received_at`, reference and reason. Amounts use Decimal and four-decimal rounding. The request digest is bound to the authenticated tenant and operator. Reusing the key with different payment details is rejected.

The payment is confirmed immediately because an authorized operator is recording funds already received. The API writes an immutable payment, posts the journal and appends an operator audit event in one transaction.

## Gateway payment intent

`POST /operator/payment-intents`

This creates a tenant-bound amount/currency/order reference for a configured provider. The provider adapter or external checkout workflow must supply a unique `provider_order_reference`. The current milestone does not create a hosted checkout session.

Required fields: `subscriber_id`, `provider`, `gateway_account_key`, `provider_order_reference`, decimal-string `amount`, uppercase `currency`, and timezone-aware `expires_at`. The intent is immutably bound to the selected tenant-owned provider account, and webhook processing must match that exact account alias. The intent expires within seven days. The tenant must configure a gateway account using the credential-management API below. A provider-specific verifier factory must also be registered by server-side application code.

## Gateway account credentials

- `POST /operator/payment-gateway-accounts`: create or rotate an account. Body fields are `provider`, `account_key`, and a flat `credentials` object containing provider-specific string values.
- `GET /operator/payment-gateway-accounts`: list tenant-owned account metadata. Secret values, ciphertext and KMS-wrapped keys are never returned.
- `DELETE /operator/payment-gateway-accounts/{provider}/{account_key}`: disable an account without deleting its credential history.

All credential-management routes require `billing:gateway:manage`, an MFA-verified operator session, CSRF and origin validation. Credential values are envelope-encrypted with AES-256-GCM and a dedicated payment-credential KMS context. Each rotation creates a new immutable version and atomically switches the active version. Configure `PAYMENT_GATEWAY_KMS_KEY_ID`, AWS KMS permissions and the `aws-kms` optional dependency before enabling this workflow.

## Gateway webhook

`POST /webhooks/payments/{provider}/{account_key}`

Required headers:
- `X-Gateway-Signature`
- `X-Gateway-Timestamp`

This endpoint does not use browser cookies or CSRF. The provider/account alias is resolved against the server-owned credential table, which fixes the tenant and active credential version before signature verification. The request body and query string can never select a tenant or credential. A provider-specific verifier factory must be registered by server-side application code and validate its own signature, authenticated timestamp/replay window and payload format before returning a canonical verified event. Do not assume every provider uses the same HMAC scheme.

Unknown or disabled aliases fail closed. A credential record alone does not enable a provider: without a server-registered verifier factory, the webhook returns service unavailable. No concrete provider is certified by this generic routing layer.

The canonical event contains provider event ID, order reference, external transaction ID, status, amount, currency, provider event timestamp and SHA-256 payload digest. Raw webhook bodies and signature secrets are never persisted.

The server verifies the order reference, exact amount/currency, event time and intent state before recording any payment:
- `pending`: records the event; no payment or journal is created.
- `failed` / `cancelled`: moves a pending intent to that terminal state; no payment or journal is created.
- `confirmed`: creates one immutable payment and balanced journal, then marks the intent confirmed.
- Unknown orders, amount/currency mismatches, expired events and reused transaction IDs are recorded as rejected events without posting money.

A retry with the same provider event ID and payload digest returns the original outcome. Reusing an event ID with a different digest is rejected. A distinct event ID referring to the same already-confirmed intent and external transaction returns the existing payment instead of posting again.

## Operator-triggered payment reconciliation

`POST /operator/payment-intents/{intent_id}/reconciliation`

Required headers:
- `Idempotency-Key`: a client-generated value up to 128 characters.
- `X-CSRF-Token`: existing operator CSRF double-submit token.

The route requires `billing:write`, Origin validation and CSRF validation. The authenticated tenant determines intent ownership. The request cannot supply a provider, account, amount, currency, order reference, environment, credentials or provider URL. A server-generated SHA-256 idempotency scope prevents duplicate operator requests for the same tenant, intent and key.

Only pending intents with an active merchant account can be enqueued. The response returns a job identifier and current queue state, not a payment confirmation. A queued request is not evidence that the provider was queried or that funds were received.

Migration 0052 adds a durable queue with tenant-bound intent/account foreign keys, `SKIP LOCKED` claims, UUID lease tokens, monotonically increasing lease generations and append-only attempt history. Expired leases are recovered to bounded retry or dead-letter states. A stale worker cannot complete a newer lease.

The worker framework is present but deliberately refuses to lease jobs until a server-owned provider query adapter is registered. No dynamic module loading from tenant data or arbitrary environment paths is allowed. Provider query adapters must validate exact provider/account/environment/order/amount/currency facts and, for a confirmed result, pass a canonical `VerifiedGatewayEvent` through `process_verified_gateway_event` before reporting success. The reconciliation queue itself never posts payments or journal entries.

Pending and unknown provider results are retried with bounded exponential backoff. Failed, cancelled, unsupported or mismatched evidence is routed to review, not silently treated as a successful payment. This workflow does not release risk-held transactions.

## Payment reconciliation worker

The durable reconciliation queue and worker are implemented in feature PRs #119–#121. The worker claims only providers present in its immutable server-owned adapter registry. PostgreSQL filters each lease batch by those exact provider keys; a provider cannot consume another provider's jobs. An empty registry does not recover or lease jobs. See `docs/PAYMENT_RECONCILIATION_WORKER_V1.md` for the safety contract and current registration status. Queueing reconciliation is not payment confirmation. Only the canonical verified-event processor can record confirmed funds and post the associated journal.

## Read payments

- `GET /operator/payments`: tenant-scoped list with optional `subscriber_id` and `channel`; `limit` is 1 to 100 and `offset` is bounded.
- `GET /operator/payments/{payment_id}`: tenant-scoped payment detail.

All operator endpoints use the existing MFA-verified session and centralized RBAC. Manual/intent mutations use `billing:write`; reads use `billing:read`. Webhook callbacks use the active encrypted account binding and server-registered provider verifier factory.

## Deliberate v1 exclusions

- Invoice allocation and customer-credit application are implemented separately in `docs/PAYMENT_ALLOCATION_API_V1.md`.
- Refund recording is implemented separately in `docs/REFUND_API_V1.md`; external payout initiation, chargebacks and disputes remain unsupported.
- Receipt numbering and PDF/email receipts.
- Hosted checkout creation and provider-specific adapters.
- Gateway fees, withholding, FX, tax and fiscal-period close.
- Live gateway interoperability claims. A provider is not supported until its exact adapter, credentials, signature/replay behavior, staging fixtures and live sandbox evidence are reviewed.

Do not represent a pending intent or webhook event as confirmed funds. Do not represent a confirmed payment as invoice settlement until an allocation is recorded.
