# Payment Gateway Operator Console v1

## Status

Frontend integration contract and screen specification. This document does not implement UI components, enable provider processing, certify a merchant account, or authorize live payments.

The backend remains authoritative for tenant scope, provider configuration, credential storage, payment state, reconciliation, risk review, audit and accounting. The browser is a presentation client only.

## Scope

The first operator-console slice covers:

1. Gateway account inventory and safe credential create/rotate/disable workflows.
2. Payment intent list and detail.
3. Reconciliation request and queue status.
4. Risk-review queue, evidence detail and controlled review actions.
5. Provider readiness and explicit environment/live-mode warnings.

Supported provider identifiers in this slice: `sslcommerz`, `stripe`, and `bkash`. Display only providers and capabilities returned by backend-owned configuration or capability contracts. Do not infer readiness from a credential record.

Out of scope: Nagad, payout execution, external refund initiation, recurring payments, saved payment methods, production activation, and any browser-side provider API calls.

## Navigation and screens

### Billing > Payment gateways

Gateway account table columns:

- Provider and merchant account alias.
- Account status and active credential version metadata, when returned.
- Environment/readiness state returned by the backend.
- Last updated timestamp and actor, if the API exposes them.
- Available actions based on effective permissions.

Actions:

- Create account.
- Rotate credentials.
- Disable account after a confirmation preview.
- Open account detail and audit history where supported.

Never display, echo, cache or log submitted credential values after the mutation request. The list/detail response must contain metadata only. The form must clear secret fields after success or failure and must not repopulate them from server data.

Credential management requires the backend's `billing:gateway:manage` permission, recent MFA, CSRF and Origin validation. UI gating is convenience only; the backend remains the enforcement point.

### Billing > Payments

Use server-side filtering and pagination. The list should distinguish payment intent state from payment/ledger state. Never label a pending intent, checkout creation, queued reconciliation job or unknown provider result as paid.

Suggested filters, only where supported by the API:

- Provider and merchant account.
- Intent/payment status.
- Subscriber identifier or server-returned display identity.
- Created/expiry time range.
- Amount and currency.

Detail view should show immutable intent facts, checkout session metadata, canonical payment reference, provider transaction reference, reconciliation history and audit references only when returned by authorized APIs.

### Payment reconciliation

The operator action submits a reconciliation request for an eligible pending intent. The browser sends only the documented idempotency key and CSRF token. It must not submit provider, merchant account, amount, currency, order reference, environment, credential, callback URL or tenant ID.

The success message must say that reconciliation was queued, not that payment was confirmed. Refresh the job/intent state through the documented read API. Respect bounded polling and stop when the job reaches a terminal state or the operator leaves the page.

Queue states must be rendered distinctly: queued/pending, leased/running, retry scheduled, completed/confirmed, review required, and dead letter, but only use labels that match actual API enum values. Unknown future values must render as an explicit unknown state and must never be mapped to success.

### Risk review

Provide a dedicated queue with status filters and a detail page for immutable evidence metadata. Do not display raw webhook bodies, signatures, access tokens, decrypted credentials or KMS material.

Review actions are separate from payment confirmation:

- Request review.
- Record an independent decision with a reason.
- Release only a cleared review, where the current operator is authorized and recent MFA is satisfied.

The UI must explain that clearing a review does not post a payment. The separate release action is the only operation that may invoke canonical verified-payment processing. The requester must not be allowed to approve their own request; the backend/database enforces this.

Every release requires a confirmation preview showing the exact server-returned provider, merchant account, intent, external transaction, amount and currency. Do not allow editing these facts. After submission, show the backend result and payment reference; do not optimistically update accounting balances.

## API integration rules

Use the existing backend contracts as the source of truth:

- `docs/PAYMENT_API_V1.md`
- `docs/PAYMENT_GATEWAY_RISK_REVIEW_API_V1.md`
- `docs/PAYMENT_GATEWAY_LIFECYCLE_CONTRACT_V1.md`
- `docs/PAYMENT_RECONCILIATION_WORKER_V1.md`
- `docs/PAYMENT_RECONCILIATION_OPERATIONS_V1.md`
- Provider-specific checkout and reconciliation contracts for SSLCommerz, Stripe and bKash.

Before implementing each screen, verify the current OpenAPI route, response schema, permission dependency and error behavior against the running backend. Do not invent missing read endpoints or enum values. If a required read API is absent, create a backend API contract and implementation PR first.

All browser requests:

- Use same-origin HTTPS and credentials.
- Keep the operator session in the HttpOnly cookie.
- For state-changing requests, send the CSRF token using `X-CSRF-Token` and rely on the configured Origin check.
- Never send a tenant ID as authoritative input.
- Never call Stripe, bKash or SSLCommerz APIs directly from browser code.
- Never place merchant credentials, database URLs, KMS identifiers with sensitive context, service tokens or monitoring bearer tokens in public environment variables.
- Do not persist sensitive responses or form secrets in localStorage/sessionStorage.
- Treat 401, 403, 409, 422, 429 and 503 as distinct states. Respect integer `Retry-After` and never retry writes automatically.

## Provider presentation

Provider-specific fields must be driven by server-owned schemas/capabilities, not by a generic free-form credential editor. The form may show provider-specific labels and validation, but secret field names and requiredness must match the backend contract exactly.

- SSLCommerz: keep sandbox/live environment distinction visible. Official sandbox certification remains an external release gate.
- Stripe: show account readiness only from verified backend metadata. Do not imply direct Stripe onboarding is available to every Bangladesh-registered business.
- bKash: use the pinned Tokenized Checkout flow represented by backend contracts. Never treat browser return parameters as settlement proof.

All live-mode indicators must remain disabled in this first console release. Do not add a control that can enable a live-mode environment flag.

## Design and accessibility

Follow `docs/UI_UX_DESIGN_SYSTEM.md` and `docs/FRONTEND_ARCHITECTURE.md`.

Required states for every screen: loading, empty, stale, error, permission denied, validation failure, conflict, rate limited and service unavailable where applicable.

- Use tabular numerals for amounts and identifiers.
- Always show currency beside monetary values.
- Show timestamps with timezone context.
- Use status text and icons, not color alone.
- Provide keyboard-accessible tables, dialogs and forms.
- Destructive actions require a confirmation dialog with explicit cancel and confirm actions.
- Provide an accessible text/table equivalent for any charts.
- Avoid polling loops and unbounded event history requests.

## Acceptance criteria

1. Gateway account secrets are never returned by read APIs or retained in browser storage/logs.
2. Tenant scope is never selected by browser-supplied tenant IDs.
3. Permission checks are enforced by the backend; UI action visibility follows effective permissions.
4. Reconciliation requests are displayed as queued until authoritative processing returns a confirmed result.
5. Pending, failed, cancelled, unknown, review-required and dead-letter outcomes cannot be displayed as paid.
6. Risk review decision and release are separate actions with recent MFA, audit and independent-approver rules preserved.
7. Live processing remains disabled; no live-mode toggle is added.
8. All requests respect CSRF, Origin, no-store, rate limits and Retry-After behavior.
9. All screens include loading, empty, stale, error and permission-denied states.
10. Component, API-contract and Playwright tests cover credential redaction, tenant isolation, denied actions, reconciliation idempotency, risk-review separation and no optimistic financial success.

## Delivery sequence

1. Implement the shared authenticated operator application shell and typed API client.
2. Implement gateway account metadata list and credential create/rotate/disable forms.
3. Implement payment intent list/detail and reconciliation request status.
4. Implement risk-review queue/detail and controlled actions.
5. Add provider sandbox evidence/status presentation only after a backend-owned certification evidence contract exists.

Keep each implementation slice in a separate reviewable PR. Do not merge automatically.
