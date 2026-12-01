# Project State

Last updated: 2026-12-01

## Repository
- Project: ISP RADIUS Enterprise V2
- Repository: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global
- Active branch: main
- V1 is out of scope. Do not modify V1.

## Completed backend capabilities
- Tenant-scoped RADIUS authentication, accounting event ingestion, idempotent session projection and usage metering.
- CoA/Disconnect durable outbox, fenced worker leases, retry handling and RFC 5176 UDP transport foundation.
- Operator authentication, secure sessions, explicit RBAC, WebAuthn/TOTP MFA, recovery codes and dual-control reset/provisioning.
- Security notification outbox, SMTP delivery worker, retry/dead-letter handling and delivery observability.
- Notification dead-letter listing and bounded, audited replay with recent MFA and password re-authentication.
- Notification dashboard API with tenant-scoped queue health and delivery metrics.
- Centralized per-route operator RBAC with explicit admin permissions and deny-by-default behavior.
- PostgreSQL-backed distributed API rate limiting for operator routes and RADIUS authentication, authorization and accounting.
- Rate-limit responses, Retry-After, fixed-window counters, bounded expiry cleanup and security documentation.
- Pluggable subscriber authentication dispatcher with the existing Argon2id PAP verifier as the only production registration.

## Current security and integration invariants
- Browser uses the operator session cookie and CSRF token flow. No service credentials or monitoring bearer tokens in browser bundles.
- Tenant scope is derived from the server-side operator session.
- Every tenant-owned query includes the authenticated tenant ID.
- Every privileged mutation is backend-authorized, CSRF-protected, MFA-gated where specified, and audited.
- Rate-limit keys are one-way SHA-256 digests. Raw IP addresses and usernames are not stored in the rate-limit table.
- Operator rate limits are shared across API workers through PostgreSQL. Protected operator routes fail closed if the rate-limit store is unavailable.
- Client IP uses the direct network peer. Forwarded headers are not trusted implicitly.
- Frontend must handle 429 responses and Retry-After without retry loops. See docs/FRONTEND_INTEGRATION.md.
- Keep module architecture in docs/ARCHITECTURE.md and security rules in docs/OPERATOR_CONSOLE_SECURITY.md.
- All FreeRADIUS integration work must follow the version-pinned FreeRADIUS Server 3.2.12 Concepts and detailed documentation, verify relevant RFC/module behavior, and record unresolved concepts instead of guessing. See docs/FREERADIUS_3_2_REFERENCE_STANDARD.md.
- Subscriber authentication remains PAP-only over the configured protected FreeRADIUS REST channel. The dispatcher rejects unregistered methods before database access; Argon2id hashes cannot be converted into CHAP/MS-CHAPv2 credential material.
- Do not add plaintext subscriber passwords or unprotected NT hashes. See docs/AAA_PASSWORD_COMPATIBILITY.md.

## Database
- Latest schema migration: 0027_api_rate_limits.sql.
- Apply numbered migrations in order. Back up production databases and test migrations against PostgreSQL 16+ before rollout.
- Schedule bounded cleanup of expired API rate-limit rows.

## Verified quality gates
- GitHub Actions CI: successful for commit e952f3fb09d97e179b898fb246b775e8efbc4119.
- Unit/PostgreSQL test suite: 282 passed.
- Ruff: passed.
- Workflow: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/46439163222

## Next work
1. Add FreeRADIUS 3.2 configuration syntax validation and target-distribution integration tests for the PAP-only virtual-server policy.
2. Select and threat-model a secure MS-CHAPv2 verifier architecture before changing credential storage.
3. Implement protocol-specific credential provisioning and FreeRADIUS integration only after the verifier decision.
4. Keep CHAP and EAP as separate design/implementation gates; do not claim support prematurely.
5. Tune rate-limit thresholds against real NAS and operator-console traffic before production rollout.
6. Apply the FreeRADIUS 3.2.12 reference standard to every AAA integration change and resolve protocol design gates before implementation.
7. Begin full frontend integration only after the required backend APIs and contracts are stable.
