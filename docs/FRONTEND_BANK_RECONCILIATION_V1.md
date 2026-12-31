# Frontend Bank Reconciliation Workspace V1

## Route and access
- Route: `/reconciliation`
- Reads require the existing `billing:read` operator permission and tenant-scoped session.
- Batch listing: `GET /operator/reconciliation/statements?limit=50&offset=0`
- Batch report: `GET /operator/reconciliation/statements/{batch_id}/report`
- Statement lines: `GET /operator/reconciliation/statements/{batch_id}/lines?limit=100&offset=0`

## Batch inventory contract
The new list endpoint returns recent batches for the authenticated tenant only, ordered by import time descending and bounded to 100 rows per request. It exposes safe batch metadata and totals, not the raw bank statement file or its contents.

## Workspace behavior
- Shows imported file name, period, currency, line count, credit/debit totals, import timestamp and batch state.
- Shows matched/unmatched counts and amount totals from the authoritative report endpoint.
- Shows statement line references, direction, amount and active match source.
- Supports bounded pagination for batches and statement lines.
- Uses decimal-string values for all money display.
- No bank statement import, automatic/manual match, unmatch or batch-close controls are exposed.
- All data requests use the existing same-origin operator API client, session cookies and no-store caching. Tenant isolation remains backend-enforced.

## Financial safety
The workspace is review-only. It does not create payment/refund records, journal entries, allocations or reconciliation matches. Unmatched statement lines remain visible and are not treated as settled accounting activity.
