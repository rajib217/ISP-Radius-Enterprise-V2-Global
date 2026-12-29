# Frontend Session Monitoring V1

Status: Integrated with the existing authenticated FastAPI monitoring BFF. Read-only.

## Endpoints

- `GET /operator/monitoring/sessions`
  - Query: `state` (online, stale, offline), `search` (username/session ID), `nas_identifier`, `stale_after_seconds`, `limit` (1-200), `offset` (0-1,000,000).
  - Response: `{ items, limit, offset }`.
  - Tenant identity is derived from the operator session. The browser must not send a tenant ID.
- `GET /operator/monitoring/sessions/summary`
  - Query: `stale_after_seconds` (30-86400).
  - Response: `total_sessions`, `online`, `stale`, `offline`, `input_octets`, `output_octets`.
  - Requires `sessions:read`.

## Frontend implementation

- `src/lib/operator-api.ts` contains typed response models, safe HTTP error mapping, and request helpers.
- `src/app/sessions/page.tsx` provides session counts, server-side filters, bounded offset pagination and a responsive session table.
- Requests use same-origin credentials and `cache: no-store`. No service bearer token, tenant ID or database credential is exposed to the browser.
- The summary endpoint and list endpoint are requested together. API failures are displayed as recoverable errors; no metrics are fabricated.
- Search and NAS filters are submitted to the backend. State filtering uses only backend-supported values.
- This page is read-only. It does not issue disconnect, CoA, credential-reset or billing actions.

## Data interpretation

- Online: active session with an accounting update within the configured stale threshold.
- Stale: session remains marked active but its last accounting update is overdue. It is not proof of disconnection.
- Offline: accounting has marked the session stopped.
- Input/output octets are cumulative accounting counters. The UI labels them downloaded/uploaded according to the current RADIUS accounting convention; verify NAS vendor counter semantics during vendor integration.

## Subscriber directory boundary

The current backend has no general subscriber-directory list/search endpoint in the operator BFF. The frontend therefore does not invent `GET /operator/subscribers` or display placeholder subscriber records. Subscriber CRUD, plan assignment, account status and credential workflows must wait for a reviewed tenant-scoped backend contract with dedicated permissions and audit coverage.
