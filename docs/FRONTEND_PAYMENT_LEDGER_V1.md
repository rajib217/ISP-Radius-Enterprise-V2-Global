# Frontend Payment Ledger V1

## Status

Read-only operator workspace implemented in the frontend. The backend payment list API is authoritative for tenant scope, payment facts, confirmation timestamps and monetary values.

## Route and API

- Workspace: `/payments`
- API: `GET /operator/payments`
- Permission: `billing:read`
- Supported query parameters: `channel`, `limit` (1–100), and `offset`.
- The frontend requests 50 records per page and uses server-provided total/limit/offset metadata.

## Display

The workspace displays payment number, amount/currency, channel, source kind, reference or gateway account alias, and confirmation timestamp. It supports server-side channel filtering and pagination, plus local search and sorting within the loaded page.

Amounts are rendered from the server's decimal-string value. The browser does not recalculate allocations, balances, invoice settlement or accounting entries.

## Security and financial boundaries

- The page is protected by the operator session gate.
- Tenant scope is derived by the backend from the authenticated operator session. No tenant ID is accepted from the browser.
- Requests use the shared same-origin operator API client, session cookies and `cache: no-store`.
- The workspace is GET-only. It does not create payments, allocate customer credit, issue refunds, reverse allocations or mutate financial records.
- A confirmed payment is not automatically invoice settlement. Payment allocation remains a separate accounting workflow.
- No service credential, gateway secret or monitoring API key is exposed to the browser.

## Acceptance checks

- Authenticated read-only route and tenant-scoped API contract.
- Bounded pagination and supported channel filters.
- Explicit loading, empty and API error states.
- Decimal-string amount display and confirmation timestamp.
- No optimistic financial state or write action.
