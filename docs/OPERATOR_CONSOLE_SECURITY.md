# Operator Console Security Boundary

## Status
Operator authentication includes Argon2id password verification, tenant selection, opaque HttpOnly sessions, CSRF/Origin checks, login throttling, append-only audit, WebAuthn, TOTP/KMS, one-time recovery codes and dual-control factor reset. MFA enforcement defaults to enabled. A password-only login with no enrolled factor is denied in production; legacy sessions without an MFA verification timestamp are also rejected. The approved MFA design is documented in [Operator MFA Design](OPERATOR_MFA_DESIGN.md). The `/monitoring/*` bearer-token mechanism remains service-to-service only. The read-only monitoring BFF is implemented at `/operator/monitoring/sessions` and `/operator/monitoring/sessions/summary`; it derives tenant scope from the operator session and enforces `sessions:read`. Permission enforcement for future write routes remains pending.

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
- Rate-limit login and recovery endpoints; avoid account enumeration.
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
- Apply all migrations through `0020_operator_session_mfa_verification.sql` before enabling operator access. The automated first-factor provisioning workflow is still pending; keep production console rollout blocked until a controlled, tested onboarding procedure exists. Do not enable password-only bootstrap.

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
