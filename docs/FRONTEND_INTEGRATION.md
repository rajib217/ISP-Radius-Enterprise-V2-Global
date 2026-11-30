# Frontend Integration Contract

## Architecture
The browser talks only to the authenticated operator API/BFF over HTTPS. PostgreSQL, SMTP credentials, monitoring bearer tokens and service credentials remain server-side. The operator session is an HttpOnly cookie; JavaScript must not read or persist it.

## Request rules
- Send same-origin requests with credentials enabled.
- For state-changing requests, read the non-HttpOnly `operator_csrf` cookie and send its value in `X-CSRF-Token`; include the configured Origin through normal browser behavior.
- Never send a trusted tenant ID from the browser. Tenant context comes from the authenticated session.
- Treat 401 as session expiry, 403 as permission/MFA denial, 409 as a business-state conflict, 422 as input validation, and 503 as temporary service unavailability.
- Do not store sensitive API responses in localStorage/sessionStorage. Operator responses are no-store.

## Notification administration
See [Notification Dashboard API Contract](NOTIFICATION_DASHBOARD_API.md).
- Dashboard: `GET /operator/notifications/dashboard?window_hours=24`.
- Dead letters: `GET /operator/notifications/dead-letter?limit=50&offset=0`.
- Replay: `POST /operator/notifications/{id}/replay` with CSRF header and password body. Require a confirmation dialog explaining that replay queues a new delivery attempt and does not guarantee exactly-once SMTP delivery.
- Hide privileged actions from unauthorized roles for usability, but rely on backend authorization for security.
- Provide loading, empty, stale-data, error and permission-denied states.

## UI standards
Follow [Enterprise UI/UX Design System](UI_UX_DESIGN_SYSTEM.md): accessible tables, explicit units, timezone-aware timestamps, meaningful charts, responsive layouts, keyboard support and WCAG 2.2 AA core workflows. Do not use color alone to communicate status.
