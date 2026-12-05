# Receipt API v1

Status: implementation under review on `feature/payment-receipts-v1`.

## Scope

Receipt v1 creates immutable, reprintable receipt records for:
- A confirmed payment already recorded by Payment Intake v1.
- A refund already recorded by Refund Recording v1.

Receipt issuance does not create or change a payment, refund, allocation or journal. It stores a snapshot of the source event and links to its posted journal. One receipt is allowed per payment and one per refund. Repeated issue requests return the existing receipt.

## Issue a payment receipt

`POST /operator/payments/{payment_id}/receipt`

The authenticated operator must have billing write permission and pass the existing origin and CSRF checks. The server verifies the confirmed payment, locks the payment row, captures subscriber/payer and source-event details, allocates a tenant/year receipt number and stores the immutable receipt.

## Issue a refund receipt

`POST /operator/refunds/{refund_id}/receipt`

The refund must already exist as an immutable, recorded refund. The receipt uses the original payment's subscriber and payer snapshot when a payment receipt exists; otherwise it captures the current subscriber details. It links to the refund's posted compensating journal.

## Read and reprint

- `GET /operator/payments/{payment_id}/receipt`
- `GET /operator/refunds/{refund_id}/receipt`
- `GET /operator/receipts/{receipt_id}`

The response includes the receipt number, source type, amount, currency, channel, external reference, reason, subscriber name and username snapshots, payer snapshot, source event time, issue time, issuing operator and source journal ID. The client can use this immutable response to render or print the receipt.

## Integrity and security

- Tenant and actor are derived from the authenticated operator session.
- Receipt issue requires billing write permission, origin validation, CSRF and audit logging.
- Receipt reads require billing read permission.
- PostgreSQL verifies source amount, currency, channel, reference, reason, event timestamp, subscriber, payer snapshot and posted journal.
- A partial unique index permits only one receipt per payment or refund.
- Payment-row locking serializes concurrent duplicate issue requests.
- Receipt rows are append-only. Reprinting reads the same stored snapshot and never creates another receipt.
- Receipt numbers are tenant-scoped and sequential within the issue year.
- The receipt stores no card PAN, bank credentials, provider secrets or raw webhook payloads.

## Deliberate exclusions

- PDF generation, email/SMS delivery and printer-specific templates. The API provides the immutable data contract for the frontend print template.
- Automatic receipt creation during payment confirmation.
- Receipt voiding or editing. Corrections require an explicit audited process.
- Tax invoice or VAT-compliant fiscal receipt claims. Tax policy and jurisdictional requirements remain a separate release gate.
- Settlement reconciliation and bank statement import.

## Acceptance tests

PostgreSQL integration coverage must verify payment and refund receipt creation, source-journal linkage, idempotent replay, stable subscriber snapshots, concurrent duplicate issue, tenant isolation and append-only history. CI does not replace local printer, tax-policy or staging acceptance.
