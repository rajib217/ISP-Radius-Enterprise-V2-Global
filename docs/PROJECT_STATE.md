# Project State

Last updated: 2026-12-01

## Repository
- Project: ISP RADIUS Enterprise V2
- Repository: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global
- Active development is on feature branches with pull requests targeting main. V1 is out of scope; do not modify V1.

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
- Versioned RADIUS protocol capability contract at GET /radius/capabilities, with PAP as the only production-enabled method and representative request-attribute fixtures for PAP, CHAP, MS-CHAPv2 and EAP.
- MS-CHAPv2 verifier threat model and architecture decision gate documented; external verifier is the preferred proof-of-concept candidate, with no credential or production protocol changes.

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
- The FreeRADIUS policy fragment explicitly rejects CHAP/MS-CHAP/EAP attributes before the PAP branch when merged into the active virtual server. See deploy/freeradius/README.md.
- Never add plaintext subscriber passwords or unprotected NT hashes. See docs/AAA_PASSWORD_COMPATIBILITY.md and docs/MSCHAPV2_VERIFIER_THREAT_MODEL.md.
- Frontend must not advertise CHAP, MS-CHAP or EAP as available subscriber authentication methods. Read the versioned capability contract instead; see docs/RADIUS_PROTOCOL_CAPABILITIES.md.
- FreeRADIUS integration now has a containerized runtime test harness that executes the production PAP-only policy fragment and REST module against an isolated mock API. Its CI result is a release gate; it does not replace target-distribution or physical-NAS validation. See docs/FREERADIUS_REST_INTEGRATION_TESTS.md.

## Database
- Latest schema migration: 0027_api_rate_limits.sql.
- Apply numbered migrations in order. Back up production databases and test migrations against PostgreSQL 16+ before rollout.
- Schedule bounded cleanup of expired API rate-limit rows.

## Verified quality gates
- GitHub Actions CI: successful for PR #2 head commit b0664903a415dd8457ec6b964d039a03206c39f4 (workflow run 46648396058).
- PR #3 FreeRADIUS validator: GitHub Actions CI successful for head e4ee71fe9ccbdfdd6a7022b50a642607416508a1 (workflow run 46654120601).
- PR #5 live FreeRADIUS REST integration: GitHub Actions CI successful for head b9732928a22c1992780b5a1763781426996569e9 (workflow run 46684532534); 301 passed, 1 warning; Ruff passed; FreeRADIUS 3.2.11 PAP/negative-method/accounting integration passed.
- Local unit/PostgreSQL test suite: 285 passed, 5 skipped; Ruff passed on the same working tree after import sorting.
- Earlier baseline workflow: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/46439163222

## Next work
1. Build a non-production external-verifier proof-of-concept only after defining tenant-safe external identity mapping and pinning supported Samba/FreeRADIUS package versions. No production credential or protocol changes are approved.
2. Verify the PAP-only policy and REST module with the exact FreeRADIUS 3.2 package on each supported target distribution; run controlled PAP and negative CHAP/MS-CHAP/EAP NAS tests. The containerized 3.2.11 mock-API integration test is an additional CI gate, not a substitute for this deployment validation.
2. Select and threat-model a secure MS-CHAPv2 verifier architecture before changing credential storage.
3. Keep CHAP and EAP as separate design/implementation gates; do not claim support prematurely.
4. Tune rate-limit thresholds against real NAS and operator-console traffic before production rollout.
5. Apply the FreeRADIUS 3.2.12 reference standard to every AAA integration change and resolve protocol design gates before implementation.
6. Begin full frontend integration only after the required backend APIs and contracts are stable.
