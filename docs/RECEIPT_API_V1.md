# Receipt API v1

Status: receipt records merged in PR #30; PDF rendering is proposed in PR under review.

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
- `GET /operator/receipts/{receipt_id}/pdf`

The JSON response includes the receipt number, source type, amount, currency, channel, external reference, reason, subscriber name and username snapshots, payer snapshot, source event time, issue time, issuing operator and source journal ID. The client can also download a server-rendered PDF from the PDF endpoint. Both formats are generated from the same immutable receipt snapshot.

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

- Email/SMS delivery, tenant branding configuration and printer-specific thermal templates.
- Tax invoice or VAT-compliant fiscal receipt claims. The PDF explicitly identifies itself as a record reproduction, not a tax invoice or jurisdiction-specific fiscal receipt.
- Automatic receipt creation during payment confirmation.
- Receipt voiding or editing. Corrections require an explicit audited process.
- Tax invoice or VAT-compliant fiscal receipt claims. Tax policy and jurisdictional requirements remain a separate release gate.
- Settlement reconciliation and bank statement import.

## PDF behavior

The PDF endpoint requires the same authenticated tenant and `billing:read` permission as receipt reads. It returns `application/pdf`, a receipt-number-based filename, and `Cache-Control: no-store`. It renders only the stored receipt snapshot, escapes customer/provider text, and does not query or mutate payment, refund or journal state. The document uses an A4 layout and makes no tax/fiscal compliance claim.

## Acceptance tests

PostgreSQL integration coverage must verify payment and refund receipt creation, source-journal linkage, idempotent replay, stable subscriber snapshots, concurrent duplicate issue, tenant isolation and append-only history. CI does not replace local printer, tax-policy or staging acceptance.
