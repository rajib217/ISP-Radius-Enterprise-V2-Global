# Frontend Operator Refund Ledger Workspace V1

## Route and access
- Route: `/refunds`
- Requires an authenticated operator session.
- Payment inventory: `GET /operator/payments?limit=100&offset=0`.
- Payment balance: `GET /operator/payments/{payment_id}/credit-balance`.
- Posted refund history: `GET /operator/payments/{payment_id}/refunds?limit=100&offset=0`.
- Backend `billing:read` authorization and tenant isolation remain authoritative.

## Workspace behavior
- Lists recent confirmed payments and supports local search/sort.
- Selecting a payment loads the server-owned payment/refund balance and immutable refund history.
- Shows refund timestamp, amount, channel, external reference, reason, operator identifier and compensating journal identifier.
- Clearly distinguishes posted refunds from pending/approved refund requests, which remain in the separate Refund approvals workspace.
- Uses decimal-string money values and the source currency.
- Cancels detail requests when the selected payment changes or the page unmounts.
- Displays the latest 100 refunds for a selected payment and reports the total count.

## Financial safety
- Read-only. No refund request, approval, rejection or refund-recording controls are exposed.
- Refunded totals come from the backend credit-balance endpoint, not client-side aggregation.
- Refund records remain immutable and linked to their journal entries.
- Tenant isolation and `billing:read` permission are enforced by the backend.
