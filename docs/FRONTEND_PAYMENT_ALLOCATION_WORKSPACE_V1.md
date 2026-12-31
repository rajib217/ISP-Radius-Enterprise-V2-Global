# Frontend Payment Allocation Workspace V1

## Route and access
- Route: `/payment-allocations`
- Requires an authenticated operator session.
- Payment inventory uses `GET /operator/payments?limit=100&offset=0`.
- Payment credit uses `GET /operator/payments/{payment_id}/credit-balance`.
- Allocation history uses `GET /operator/payments/{payment_id}/allocations?limit=100&offset=0`.
- Existing `billing:read` permission is required by the backend APIs.

## Workspace behavior
- Lists recent confirmed payments and supports local search and sorting.
- Selecting a payment loads its authoritative payment amount, net allocated amount, refunded amount and available customer credit.
- Shows immutable allocation records, their remaining amounts and associated reversal history.
- Money values are displayed from decimal strings and use the payment currency.
- Detail requests are cancelled when the selected payment changes.

## Financial safety
- Review-only. No allocation, reversal, refund or payment mutation controls are exposed.
- Available customer credit is sourced from the backend and is not calculated from client-side assumptions.
- Invoice allocation is not represented as a payment receipt or cash movement.
- Original allocation and reversal records remain immutable and are presented separately.
- Tenant isolation and `billing:read` authorization remain enforced by the backend.
- The workspace displays the latest 100 payments and latest 100 allocations for the selected payment; it does not claim to be a complete export or audit archive.
