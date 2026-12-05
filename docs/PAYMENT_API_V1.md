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

Required fields: `subscriber_id`, `provider`, `provider_order_reference`, decimal-string `amount`, uppercase `currency`, and timezone-aware `expires_at`. The intent expires within seven days. The provider must already be registered in the server-owned gateway registry for the active tenant.

## Gateway webhook

`POST /webhooks/payments/{provider}`

Required headers:
- `X-Gateway-Signature`
- `X-Gateway-Timestamp`

This endpoint does not use browser cookies or CSRF. The provider path is resolved through a server-owned registry binding that fixes the tenant and verifier. A provider adapter must validate its own signature, timestamp/replay window and provider-specific payload format before returning a canonical verified event. Do not assume every provider uses the same HMAC scheme.

The canonical event contains provider event ID, order reference, external transaction ID, status, amount, currency, provider event timestamp and SHA-256 payload digest. Raw webhook bodies and signature secrets are never persisted.

The server verifies the order reference, exact amount/currency, event time and intent state before recording any payment:
- `pending`: records the event; no payment or journal is created.
- `failed` / `cancelled`: moves a pending intent to that terminal state; no payment or journal is created.
- `confirmed`: creates one immutable payment and balanced journal, then marks the intent confirmed.
- Unknown orders, amount/currency mismatches, expired events and reused transaction IDs are recorded as rejected events without posting money.

A retry with the same provider event ID and payload digest returns the original outcome. Reusing an event ID with a different digest is rejected. A distinct event ID referring to the same already-confirmed intent and external transaction returns the existing payment instead of posting again.

## Read payments

- `GET /operator/payments`: tenant-scoped list with optional `subscriber_id` and `channel`; `limit` is 1 to 100 and `offset` is bounded.
- `GET /operator/payments/{payment_id}`: tenant-scoped payment detail.

All operator endpoints use the existing MFA-verified session and centralized RBAC. Manual/intent mutations use `billing:write`; reads use `billing:read`. Webhook callbacks use only the configured provider verifier and server-side tenant binding.

## Deliberate v1 exclusions

- Invoice allocation and customer-credit application are implemented separately in `docs/PAYMENT_ALLOCATION_API_V1.md`.
- Refund recording is implemented separately in `docs/REFUND_API_V1.md`; external payout initiation, chargebacks and disputes remain unsupported.
- Receipt numbering, PDF/email receipts and reconciliation.
- Hosted checkout creation and provider-specific adapters.
- Gateway fees, withholding, FX, tax and fiscal-period close.
- Live gateway interoperability claims. A provider is not supported until its exact adapter, credentials, signature/replay behavior, staging fixtures and live sandbox evidence are reviewed.

Do not represent a pending intent or webhook event as confirmed funds. Do not represent a confirmed payment as invoice settlement until an allocation is recorded.
