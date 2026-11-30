# Project State

Last updated: 2026-11-30

## Repository
- Project: ISP RADIUS Enterprise V2
- Repository: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global
- Active branch: `main`
- V1 is out of scope. Do not modify V1.

## Completed and verified
- Tenant-scoped RADIUS authentication, accounting event ingestion and subscriber session projection.
- CoA/Disconnect durable outbox, fenced worker leases, retry handling and RFC 5176 UDP transport foundation.
- Operator authentication, secure sessions, role permissions, WebAuthn/TOTP MFA, recovery codes and dual-control reset/provisioning.
- Security notification outbox, SMTP delivery worker, retry/dead-letter handling and delivery observability.
- Notification dead-letter listing and bounded, audited replay with recent MFA and password re-authentication.
- Notification dashboard API: tenant-scoped queue health, queue age percentiles, retry counts and hourly successful-delivery trend.
- Notification API contracts and frontend integration guidance.
- Centralized per-route operator RBAC for self-service MFA, privileged MFA administration,
  notification inspection/replay and session monitoring. Admin permissions are explicit and
  unknown permissions fail closed.


## Current verified baseline
- Previous completed baseline before dashboard work: `7e553235bfa44764c5d6111bf338c903d15b807b`.
- Dashboard feature status is pending CI until its GitHub Actions run completes successfully. Do not mark it complete before CI success.

## Frontend integration invariants
- Browser uses the operator session cookie and CSRF token flow. No service credentials or monitoring bearer tokens in browser bundles.
- Tenant scope is derived from the server-side operator session.
- Every tenant-owned query must include the authenticated tenant ID.
- Every privileged mutation is backend-authorized, CSRF-protected, MFA-gated where specified, and audited.
- Keep API request/response schemas in `docs/NOTIFICATION_DASHBOARD_API.md`; update them whenever implementation changes.
- Keep module architecture in `docs/ARCHITECTURE.md` and frontend request/security rules in `docs/FRONTEND_INTEGRATION.md`.

## Next work
1. Run Ruff and the complete unit/PostgreSQL integration suite in CI for the notification dashboard feature.
2. Fix all failures before starting another feature.
3. Continue the next backend module with API contract, database notes, authorization matrix and tests updated alongside code.
4. Begin the full frontend in staged module integration once the core operator APIs and domain contracts are stable.
