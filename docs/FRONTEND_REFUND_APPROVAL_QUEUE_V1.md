# Frontend Refund Approval Queue V1

## Status

Read-only operator workspace at `/refund-approvals`.

## API and access

- API: `GET /operator/refund-approval-requests`
- Permission: `billing:read`
- Query parameters: optional status, limit (1–100), offset (0–1,000,000).
- Tenant scope is derived by the backend from the authenticated operator session.
- The frontend requests 50 records per page.

## Display

The queue shows refund amount and currency, payment identifier, refund channel, external reference, status and request time. Search and sorting operate on the loaded page. Status filtering and pagination use the backend API.

## Financial and security boundaries

- The page is protected by the operator session gate and uses the shared same-origin API client.
- It does not expose approve/reject controls or call the decision endpoint.
- It does not record refunds or mutate payments.
- A pending approval request is not a completed refund. Approval is not itself recorded money movement.
- The backend approval decision endpoint separately requires `billing:refund:approve`, CSRF/origin validation and recent MFA verification. This frontend slice intentionally does not implement that privileged action.
- No tenant ID is accepted from the browser and no approval data is stored in browser storage.

## Acceptance checks

- Read-only authenticated API integration.
- All documented statuses can be filtered.
- Bounded pagination, search, sorting, loading, empty and error states.
- No refund or approval mutation request is present.
