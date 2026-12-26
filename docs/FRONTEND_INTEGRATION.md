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

## Subscriber directory\n\n- Read-only directory: `GET /operator/subscribers` (requires `subscribers:read`).\n- The API derives tenant scope from the authenticated operator session; never send a trusted tenant ID.\n- Search is a case-insensitive username/full-name prefix match. Status filters and bounded pagination are server-enforced.\n- Apply migration `0051_subscriber_directory_search_indexes.sql` before deploying the endpoint.\n- The directory returns basic identity and service-plan metadata only. It does not return contact PII, password hashes or credentials.\n- Subscriber create/update, status changes, plan changes and credential operations are not part of this read-only contract.\n\n## Subscriber authentication method boundary
- The current production subscriber authentication method is PAP, backed by the server-side Argon2id verifier over the protected FreeRADIUS REST channel.
- Read `GET /radius/capabilities` for the versioned backend-owned protocol capability contract. Do not hard-code protocol availability in frontend code.
- Display only methods with `production_enabled: true`; the current contract enables PAP only.
- Do not display CHAP, MS-CHAPv1/v2 or EAP as selectable/supported methods.
- The capabilities endpoint is static deployment metadata. It does not enable a protocol or replace deployment validation.
- Any future capability selector must preserve the contract version and handle unknown future method identifiers safely.

## UI standards
Follow [Enterprise UI/UX Design System](UI_UX_DESIGN_SYSTEM.md): accessible tables, explicit units, timezone-aware timestamps, meaningful charts, responsive layouts, keyboard support and WCAG 2.2 AA core workflows. Do not use color alone to communicate status.

## API rate-limit handling
- Treat HTTP 429 as a temporary policy response, not an authentication or permission failure.
- Respect the integer Retry-After header before retrying. Do not run immediate retry loops.
- Operator responses may include X-RateLimit-Limit, X-RateLimit-Remaining and X-RateLimit-Reset. These are per-source bucket hints, not a promise that other routes share the same budget.
- A 503 from an operator endpoint may mean the shared rate-limit store is unavailable. Show a recoverable service error and avoid aggressive retries.
- Do not infer the client IP or construct rate-limit keys in browser code. The server owns the policy.




See [Subscriber Portal Identity and Session Foundation V1](SUBSCRIBER_PORTAL_IDENTITY_SESSION_V1.md) for the database identity/session boundary. Migrations 0056 and 0057, subscriber OTP authentication/session APIs, the dedicated subscriber login-delivery worker, and `/portal` frontend routes are implemented. Keep production exposure gated on HTTPS staging verification of OTP delivery, session/CSRF behavior, subscriber isolation, and invoice/receipt PDF downloads.

## Subscriber billing document access boundary

See [Subscriber Billing Document Access V1](SUBSCRIBER_BILLING_DOCUMENT_ACCESS_V1.md) before implementing customer-facing invoice or receipt delivery. Operator document routes are not customer portal routes. Subscriber browser authentication must use a separate, explicitly enrolled web identity and session, never RADIUS credentials or operator cookies. Permanent bearer links and unauthenticated document downloads are prohibited.
