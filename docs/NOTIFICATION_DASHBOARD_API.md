# Notification Dashboard API Contract

## Authentication and common rules
- Base path: `/operator`.
- Browser authentication uses the server-issued `operator_session` HttpOnly cookie. The API derives tenant scope from that session. A client-supplied `tenant_id` is never accepted as authority.
- Notification administration endpoints are Owner/Admin only and require an MFA verification within the preceding 600 seconds.
- Responses under `/operator/*` use `Cache-Control: no-store`.
- JSON timestamps are ISO-8601 with timezone offsets. Durations are seconds. Counts are integers.
- Error envelope is FastAPI's `{"detail":"..."}`; common statuses are 401 unauthenticated, 403 role/MFA denied, 422 invalid query, 503 database unavailable.

## GET /operator/notifications/dashboard
Read-only tenant-scoped queue health. Query:
- `window_hours`: integer 1..168, default 24.

Response:
```json
{
  "window_hours": 24,
  "queue": {
    "pending": 2,
    "processing": 1,
    "delivered_total": 40,
    "dead_letter": 1,
    "failed": 0,
    "retry_waiting": 1,
    "expired_processing_leases": 0
  },
  "pending_age_seconds": {"oldest": 60.0, "p50": 30.0, "p95": 55.0},
  "processing_oldest_age_seconds": 10.0,
  "window": {
    "delivered": 12,
    "delivered_after_retry": 2,
    "dead_letter_created": 1
  },
  "delivered_by_hour": [
    {"bucket_start": "2026-11-30T10:00:00+00:00", "count": 3}
  ],
  "generated_at": "2026-11-30T10:25:00+00:00"
}
```
Counts in `queue` are current tenant queue state. `delivered_total` is the all-time delivered count. `window` and `delivered_by_hour` are bounded by `window_hours`. The hourly series contains buckets with deliveries; clients may fill missing hours with zero. It does not claim to show SMTP provider acceptance beyond the worker's successful SMTP submission.

## GET /operator/notifications/dead-letter
- Owner/Admin and recent MFA required.
- Query: `limit` 1..100 (default 50), `offset` 0..1,000,000 (default 0).
- Returns `items` with id, event_type, recipient_email, attempts, last_error_code, created_at, replay_count and last_replayed_at, plus limit/offset.
- Notification payload is never returned.

## POST /operator/notifications/{notification_id}/replay
- Owner/Admin, recent MFA, Origin allowlist and CSRF validation required.
- Body: `{"password":"..."}` for password re-authentication.
- Only a tenant-owned dead-letter row can be replayed. Manual replay is capped at ten per notification.
- Success: `{"status":"requeued","notification_id":"...","replay_count":1}`.
- Failure: 400 invalid ID/body, 401 password re-authentication failed, 403 role/MFA/CSRF/origin denied, 409 not replayable or replay limit reached.
- Successful replay and immutable audit event are committed in one transaction.

## Frontend behavior
- Treat all counts as tenant-local and never cache the response.
- Refresh the dashboard on navigation and by an explicit refresh action; avoid aggressive polling.
- Show age values with units and the selected time window.
- Distinguish current queue state from historical delivery volume.
- Never display notification payloads or infer successful delivery from a queued/replayed status.
