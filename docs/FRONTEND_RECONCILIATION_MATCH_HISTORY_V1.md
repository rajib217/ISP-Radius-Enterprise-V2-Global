# Frontend Reconciliation Match History V1

## Route and access
- Route: `/reconciliation`
- Requires an authenticated operator session.
- Read-only activity endpoint: `GET /operator/reconciliation/statements/{batch_id}/match-events?limit=100&offset=0`.
- Existing backend `billing:read` permission and tenant scope apply.

## Workspace behavior
- Shows the latest 100 append-only match events for the selected statement batch.
- Displays event timestamp and type, statement-line identifier, matched payment/refund source, actor identifier and reason.
- Reports the total event count and clearly labels the 100-event display limit.
- Loads match activity alongside the selected batch report and statement lines, but isolates history failures so a history API outage does not hide the primary reconciliation report or statement lines.
- Cancels all detail requests when the selected batch changes or the workspace unmounts.
- Uses the existing same-origin operator API client, session cookies and `no-store` caching.

## Audit and financial safety
- The activity list is read-only and does not create, change or reverse matches.
- Event data is sourced from the append-only `bank_statement_match_events` history, not reconstructed from current match state.
- A reversal remains visible as a separate event even when the current statement line is unmatched.
- Tenant isolation and authorization remain enforced by the backend.
- This screen is an operator review aid, not a complete downloadable audit export. Larger histories require bounded pagination or a separately authorized export workflow.
