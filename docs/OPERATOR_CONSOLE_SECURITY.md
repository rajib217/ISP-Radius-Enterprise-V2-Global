# Operator Console Security Boundary

## Status
Operator authentication includes Argon2id password verification, tenant selection, opaque HttpOnly sessions, CSRF/Origin checks, persistent login throttling, distributed API rate limits, append-only audit, WebAuthn, TOTP/KMS, one-time recovery codes and dual-control factor reset. MFA enforcement defaults to enabled. A password-only login with no enrolled factor is denied in production; legacy sessions without an MFA verification timestamp are also rejected. The approved MFA design is documented in [Operator MFA Design](OPERATOR_MFA_DESIGN.md). The `/monitoring/*` bearer-token mechanism remains service-to-service only. The read-only monitoring BFF is implemented at `/operator/monitoring/sessions` and `/operator/monitoring/sessions/summary`; it derives tenant scope from the operator session and enforces `sessions:read`. Implemented operator routes use centralized permission dependencies.

## Required request path

```text
Browser
  -> HTTPS operator session (HttpOnly cookie)
  -> authenticated server-side BFF
  -> tenant-scoped repository
  -> PostgreSQL
```

The browser must never receive `MONITORING_API_KEY_HASHES`, a raw monitoring bearer token, a database URL, or any other service secret. Do not place these values in Vite/React public environment variables, HTML, local storage, session storage, source maps, or browser-readable configuration.

## Identity and authorization requirements
1. Authenticate a human operator against a versioned identity store. Passwords, if used, must be stored using a modern password hashing scheme such as Argon2id.
2. Resolve the operator's active tenant membership and permissions on the server for every protected request.
3. Derive tenant scope from the authenticated server-side principal. Reject client-supplied tenant overrides unless a separately authorized tenant-switch workflow validates them.
4. Define explicit permissions for read-only monitoring and each future privileged action. A monitoring viewer must not inherit CoA, disconnect, subscriber edit, or finance permissions.
5. Fail closed when identity, tenant membership, permission data, or the authorization service is unavailable.

## Browser session controls
- HTTPS only; cookies must be Secure, HttpOnly and SameSite=Lax or stricter where compatible.
- Protect state-changing requests with CSRF tokens and origin checks.
- Rotate session identifiers after login and privilege changes; enforce idle and absolute expiry.
- Provide server-side logout/revocation and prevent session fixation.
- Retain the persistent five-failure login lock and apply shared database-backed request limits to operator APIs and RADIUS authentication, authorization and accounting. Never rely on a process-local counter.
- Use generic authentication failures and security audit events without logging passwords, cookies, tokens, or secrets.
- Apply API security headers: CSP for non-HTML API responses, frame/content-type protections, referrer and permissions policies, and HSTS only on HTTPS requests. A future frontend must serve its own document CSP rather than inheriting this API-only policy.
- Operator API responses use `Cache-Control: no-store`.
- Use the reusable `require_operator_permission("resource:action")` dependency on every protected operator route. Do not rely on UI hiding as authorization.

## BFF requirements
- The BFF authenticates the browser session, checks the operator's permission and derives tenant identity before calling the private monitoring API.
- The service credential is loaded from server-side secret configuration only.
- The BFF forwards only allowlisted query parameters, validates bounds, and does not accept a tenant ID from the browser as authoritative.
- Do not create an unrestricted generic proxy. Expose narrowly scoped application routes.
- Use request timeouts, bounded response sizes, safe error mapping and correlation IDs.
- Keep API and browser origins constrained by deployment configuration.

## Monitoring dashboard data contract
The initial dashboard is read-only:
- Summary: online, stale and offline counts plus the usage counters returned by the monitoring API.
- Session list: subscriber username, NAS, session identity, start/last-update information, duration and usage counters where available.
- Filters: state, username/session search, NAS identifier, stale threshold and bounded pagination.
- Refresh must not imply that a stale session is disconnected. Show last refresh time and explain that stale means accounting updates are overdue.
- Do not add disconnect, CoA, credential reset, or billing actions to the first dashboard release.

## Delivery gates
Before browser release:
- Identity, tenant membership, login/session lifecycle, CSRF/origin checks, login throttling, role mapping and audit storage are implemented and migrated.
- Automated tests cover login, tenant selection, session lookup, CSRF rejection, logout revocation, missing BFF sessions, denied roles and session-derived tenant scope. Cross-tenant isolation tests remain required for each additional route.
- Cross-tenant access tests cover every BFF route and repository query.
- Security headers are tested, and HSTS is emitted only for HTTPS requests.
- Each operator route declares its required permission through a reusable dependency.
- Browser bundles and source maps are scanned to confirm no service secrets are present.
- CSRF, 30-minute idle expiry, 12-hour absolute expiry, revocation and login throttling are tested. Security headers are implemented. Production MFA enforcement is default-on; recovery and reset operations require recent MFA and password re-authentication. PostgreSQL integration tests cover concurrent recovery redemption and reset approval.
- UI includes loading, empty, stale-data, API-error and permission-denied states.
- A security review and deployment runbook are completed.

## Current API configuration

- `OPERATOR_ALLOWED_ORIGINS`: comma-separated exact browser origins. Required for login/logout; missing configuration fails closed.
- `OPERATOR_COOKIE_SECURE`: defaults to `true`. Setting it to `false` is permitted only when `APP_ENV` is `development` or `test`.
- `OPERATOR_MFA_ENFORCED`: defaults to `true`; `false` is permitted only in development/test. Production fails closed if disabled.
- Session lifetime: 12-hour absolute expiry and 30-minute idle timeout.
- Login throttling: five failures per email/IP pair or IP in a 15-minute window trigger a 15-minute lock.
- Operator API limits: login 20/5 minutes per direct peer IP; MFA verification 10/5 minutes; provisioning claim 8/5 minutes; other writes 60/minute; reads 120/minute. Responses include X-RateLimit headers; rejected requests return 429 and Retry-After.
- RADIUS limits: authentication 600/minute per source plus 10/5 minutes per source/username; authorization 1200/minute per source plus 60/minute per source/username; accounting 12000/minute per source. The source is the direct TCP peer, not a client-supplied NAS field.
- Rate-limit keys are SHA-256 digests stored in PostgreSQL, shared across API workers. Keep migration 0027_api_rate_limits.sql applied. Schedule bounded cleanup with prune_expired_api_rate_limits or the documented SQL maintenance task.
- Do not trust X-Forwarded-For or Forwarded unless a separately reviewed trusted-proxy implementation is added.
- Apply all migrations through `0027_api_rate_limits.sql` before enabling API rate limiting. First-factor provisioning and privileged approval flows are implemented. Production rollout still requires controlled operator onboarding, KMS/SMTP provider validation and tested recovery runbooks. Do not enable password-only bootstrap.

## Explicit non-goals for the first release
No browser-stored service bearer token, no tenant selection by arbitrary request parameter, no write operations, no claim that a stale session is offline, and no automatic cleanup or billing based on monitoring state.


## Operator RBAC permission matrix

All protected operator routes use the reusable `require_operator_permission("resource:action")`
dependency. Unknown roles and unlisted permissions are denied. Permissions are resolved from the
authenticated server-side membership, never from browser-supplied values.

| Role | Explicit permissions |
|---|---|
| owner | All permissions (`*`) |
| admin | `mfa:self`, `mfa:admin`, `notifications:read`, `notifications:replay`, `sessions:read` |
| operations | `mfa:self`, `sessions:read`, `sessions:disconnect`, `nas:read`, `nas:write` |
| billing | `mfa:self`, `billing:read`, `billing:write`, `invoices:read`, `payments:write` |
| support | `mfa:self`, `sessions:read`, `subscribers:read`, `tickets:write` |
| viewer | `mfa:self`, `sessions:read`, `subscribers:read`, `billing:read` |

Permission boundaries:
- `mfa:self`: manage the signed-in operator's own TOTP/passkey and recovery codes.
- `mfa:admin`: request/approve recovery resets and issue/approve/revoke first-factor invitations.
- `notifications:read`: view tenant-scoped notification dashboard and dead-letter queue.
- `notifications:replay`: replay a dead-letter notification with existing CSRF, recent-MFA and password checks.
- `sessions:read`: access the read-only, tenant-scoped session monitoring BFF.

Owner retains wildcard access. Admin permissions are deliberately explicit, so adding a future permission
does not silently grant it to every admin. High-risk actions retain recent-MFA, password re-authentication,
CSRF/Origin and audit controls in addition to RBAC.


## API rate limiting and operational abuse controls

- Operator routes are protected centrally in the security middleware. Fixed-window counters are stored in PostgreSQL, so limits are consistent across application workers and restarts.
- Login, MFA verification and provisioning claim routes have stricter buckets. Other operator writes and reads have separate buckets.
- RADIUS authentication and authorization use both source-wide and source-plus-username buckets. Accounting uses a higher source-wide ceiling to accommodate interim updates.
- The key table stores only SHA-256 digests. No raw IP address, username, password, challenge or token is written to the rate-limit table.
- Rate-limit persistence is fail-closed: if PostgreSQL is unavailable, protected operator requests return 503 rather than bypassing controls.
- Rate-limit rows are not tenant data. Expired rows older than one hour can be removed in bounded batches using the repository cleanup helper prune_expired_api_rate_limits.
- The API uses the direct peer IP. Deployments behind a reverse proxy must configure the network so the application sees the trusted proxy peer, or implement and review a trusted-proxy allowlist before enabling forwarded-client-IP handling.
- Fixed windows can allow a short burst at a boundary. Combine these controls with network firewalling, request-size limits, NAS source restrictions and monitoring; do not describe them as a substitute for volumetric DDoS protection.
