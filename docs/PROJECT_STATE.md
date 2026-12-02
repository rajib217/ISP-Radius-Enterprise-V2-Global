# Project State

Last updated: 2026-12-02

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
- MS-CHAPv2 verifier threat model and external-verifier non-production POC plan documented; no credential or production protocol changes.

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
- FreeRADIUS integration has a containerized runtime test harness that executes the production PAP-only policy fragment and REST module against an isolated mock API. CI covers both a digest-pinned upstream FreeRADIUS runtime and an Ubuntu 24.04 image built with the exact FreeRADIUS package versions inventoried on the native runner. Its CI result is a release gate; it does not replace a clean target-host installation or physical-NAS validation. See docs/FREERADIUS_REST_INTEGRATION_TESTS.md.

## Supported server baseline
- Initial officially supported server profile: Ubuntu Server 24.04 LTS (Noble), amd64 only.
- Ubuntu 22.04, Debian, other Ubuntu releases and non-amd64 architectures are not officially supported until separate compatibility validation is completed and documented.
- PostgreSQL target: version 16 or newer; this is a database requirement, not a promise that every PostgreSQL packaging source is supported.
- FreeRADIUS target: Ubuntu 24.04 repository FreeRADIUS 3.2.x packages, including the separate `freeradius-rest` module package. Ubuntu Noble updates currently lists `3.2.5+dfsg-3~ubuntu24.04.3`; this is a repository candidate, not yet a validated production pin. CI now installs the native packages, validates `rlm_rest.so`, and runs the package's active configuration check. Exact versions remain evidence, not immutable release pins, until target-host and live integration tests pass.
- Samba/winbind candidate packages must come from the Ubuntu 24.04 repositories. Current Noble updates candidates include Samba `2:4.19.5+dfsg-4ubuntu9.8`; the exact installed `samba-common-bin` and `winbind` versions are captured by CI. These are not approved immutable production pins. `ntlm_auth` presence is checked, but no domain join or verifier behavior is claimed by this package smoke test.
- Use `apt-cache policy` and `dpkg-query` on a clean Ubuntu 24.04 amd64 target to record repository candidate and installed versions. Keep the evidence with the deployment compatibility matrix.

## Database
- Latest schema migration: 0027_api_rate_limits.sql.
- Apply numbered migrations in order. Back up production databases and test migrations against PostgreSQL 16+ before rollout.
- Schedule bounded cleanup of expired API rate-limit rows.

## Verified quality gates
- Ubuntu 24.04 amd64 native-package smoke test and package-matched REST/PAP policy integration are configured in CI. The first run installed the expected packages but the validation script's hard-coded `/etc/freeradius/3.0` directory check failed. The script now derives the active configuration directory from the installed `freeradius-config` package file list and emits package/path diagnostics if `radiusd.conf` is absent. The corrected CI run is pending. Do not claim either native package validation or Ubuntu policy integration passed until the run and artifact are checked. These checks do not validate an MS-CHAPv2 domain integration.
- Main branch CI after PR #6 consolidation: successful (workflow run 46686674268).
- PR #7 threat-model documentation CI: successful (workflow run 46686836212; FreeRADIUS integration and unit/PostgreSQL/Ruff jobs passed).
- PR #5 live FreeRADIUS REST integration: 301 passed, 1 warning; Ruff passed; FreeRADIUS 3.2.11 PAP/negative-method/accounting integration passed.
- Local unit/PostgreSQL test suite: 285 passed, 5 skipped; Ruff passed on the earlier verified working tree.

## Current CI validation
- Latest full validation run before the config-path fix: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/46824621107. Unit/PostgreSQL/Ruff and upstream FreeRADIUS REST/PAP jobs passed; the Ubuntu job installed the packages but failed its hard-coded config-directory check, so package-matched integration was skipped.
- The config-path fix is committed on the PR #8 branch; verify the new push-triggered CI run before merging.
- The Ubuntu package-matched job must build a clean Ubuntu 24.04 image using exact FreeRADIUS package versions inventoried on the native runner, then run the existing PAP/REST integration suite against the package-provided configuration directory.
- CI validation remains pending; package versions are evidence from the CI runner, not immutable production pins.

## Next work
1. After CI passes, record the exact FreeRADIUS/Samba/winbind package versions from the artifact and validate a clean Ubuntu Server 24.04 LTS amd64 target-host installation.
2. Define and test tenant-safe external identity mapping and mapped-principal handoff using synthetic lab tenants.
3. Build the non-production external-verifier POC only after items 1 and 2 are resolved. Keep production PAP-only and make no credential schema changes.
4. Verify the PAP-only policy and REST module with exact FreeRADIUS packages on supported target distributions; run controlled PAP and negative CHAP/MS-CHAP/EAP NAS tests.
5. Keep CHAP and EAP as separate design/implementation gates.
6. Tune rate-limit thresholds against real NAS and operator-console traffic before production rollout.
7. Begin full frontend integration only after required backend APIs and contracts are stable.
