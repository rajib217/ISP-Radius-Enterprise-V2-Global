# Project State

Last updated: 2026-12-04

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
- MS-CHAPv2 verifier threat model, external-verifier non-production POC plan and tenant-safe external-principal mapping contract documented; no credential or production protocol changes.
- FreeRADIUS 3.2 deployment installer merged in PR #12. It defaults to prepare-only, supports an explicit Ubuntu 24.04 amd64 REST-module install, and leaves active virtual-server/NAS client changes operator-reviewed.
- Network adapter contract v1 merged in PR #13: typed adapter errors, server-derived request context, bounded read-only session inventory, and explicit capability enforcement.
- MikroTik RouterOS read-only PPP active-session inventory adapter merged in PR #14 (`dd545727948ca9507086e95ec8316613a08a9963`). It uses HTTPS GET only, trusted TLS, tenant-scoped username mapping, bounded response/snapshot pagination, and no device mutation. Mock/unit/PostgreSQL/Ruff, Ubuntu 24.04 package validation, and FreeRADIUS REST/PAP CI jobs passed in run [47179537988](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/47179537988). Live RouterOS CHR/hardware interoperability remains pending; no live-device compatibility is claimed.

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
- FreeRADIUS target: Ubuntu 24.04 repository FreeRADIUS 3.2.x packages, including the separate `freeradius-rest` module package. The successful CI inventory from run [46835852406](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/46835852406) recorded `3.2.5+dfsg-3~ubuntu24.04.3` for `freeradius`, `freeradius-common`, `freeradius-config`, `freeradius-rest` and `freeradius-utils` on amd64. The package's active configuration check and package-matched PAP/REST integration passed. These are observed package versions, not immutable release pins, until clean target-host and live NAS integration tests pass.
- The same CI inventory recorded `2:4.19.5+dfsg-4ubuntu9.8` for both `samba-common-bin` and `winbind`; `ntlm_auth` was present at `/usr/bin/ntlm_auth` and Samba reported `4.19.5-Ubuntu`. This verifies package availability only. No domain join, trust establishment or external verifier behavior is claimed.
- Use `apt-cache policy` and `dpkg-query` on a clean Ubuntu 24.04 amd64 target to record repository candidate and installed versions. Keep the evidence with the deployment compatibility matrix.

## Database
- Latest schema migration: 0027_api_rate_limits.sql.
- Apply numbered migrations in order. Back up production databases and test migrations against PostgreSQL 16+ before rollout.
- Schedule bounded cleanup of expired API rate-limit rows.

## Verified quality gates
- Ubuntu 24.04 amd64 native-package smoke test and package-matched REST/PAP policy integration passed in CI run [46835852406](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/46835852406). All three jobs passed: `ubuntu-24-04-radius-packages`, `test`, and `freeradius-rest-integration`. The uploaded `ubuntu-24.04-amd64-radius-package-inventory` artifact recorded exact installed versions. The Ubuntu job also validated the installed FreeRADIUS configuration and ran the PAP/REST policy integration against an image built with the inventoried package versions. This is CI evidence, not a clean target-host installation or MS-CHAPv2 domain integration.
- Main branch CI after PR #6 consolidation: successful (workflow run 46686674268).
- PR #7 threat-model documentation CI: successful (workflow run 46686836212; FreeRADIUS integration and unit/PostgreSQL/Ruff jobs passed).
- PR #5 live FreeRADIUS REST integration: 301 passed, 1 warning; Ruff passed; FreeRADIUS 3.2.11 PAP/negative-method/accounting integration passed.
- Local unit/PostgreSQL test suite: 285 passed, 5 skipped; Ruff passed on the earlier verified working tree.

## Current CI validation
- PR #12 deployment installer merge: commit `ae887d37ba00946ef92b78160e73e870f34bc843`; CI run [47104711106](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/47104711106) passed all three jobs, including Ubuntu 24.04 package validation, package-matched REST/PAP integration, upstream REST/PAP integration, unit/PostgreSQL tests and Ruff.
- Latest verified CI run: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/46835852406. All required jobs passed: Ubuntu 24.04 native package validation, unit/PostgreSQL/lint tests, and upstream FreeRADIUS REST/PAP integration.
- The Ubuntu package-matched integration built against the exact FreeRADIUS package versions installed on the native runner and passed the existing PAP accept/reject, unsupported-method rejection and accounting checks. Test-only debug configuration enables `suppress_secrets = yes`; this change is confined to the disposable integration-test configuration.
- Exact package inventory is retained as the `ubuntu-24.04-amd64-radius-package-inventory` workflow artifact. The recorded versions are evidence from the CI runner, not immutable production pins.

## Next work
1. Complete the Juniper MX read-only subscriber adapter's mock/CI validation, then validate NETCONF RPC, XML fixtures and least-privilege access on a controlled Juniper lab device. Mock tests are not live-device evidence.
2. Run a controlled MikroTik RouterOS CHR/hardware interoperability test against the merged read-only PPP session adapter. Keep all device mutations disabled.
3. Execute docs/UBUNTU_24_04_CLEAN_HOST_VALIDATION.md on a fresh Ubuntu Server 24.04 LTS amd64 staging host, then complete controlled staging PAP/NAS interoperability tests. CI package inventory is not a substitute.
4. Complete the isolated Samba AD lab plan in docs/SAMBA_AD_ISOLATED_VERIFIER_LAB.md using two independent synthetic authorities and no trust relationship.
5. Prove tenant-safe mapped-principal handoff and all fail-closed acceptance cases before any verifier runtime implementation.
6. Build the non-production external-verifier POC only after clean-host validation and mapped-principal acceptance tests pass. Keep production PAP-only and make no credential schema changes.
7. Verify the PAP-only policy and REST module with exact FreeRADIUS packages on supported target distributions; run controlled PAP and negative CHAP/MS-CHAP/EAP NAS tests.
8. Keep CHAP and EAP as separate design/implementation gates.
9. Tune rate-limit thresholds against real NAS and operator-console traffic before production rollout.
10. Begin full frontend integration only after required backend APIs and contracts are stable.


## Isolated verifier lab decision (2026-12-02)
- Selected first non-production authority: Samba AD, in a disposable isolated lab. Windows AD is deferred to a separate compatibility phase.
- Lab topology, version evidence, synthetic fixtures, helper research gates, security acceptance cases and cleanup requirements are documented in docs/SAMBA_AD_ISOLATED_VERIFIER_LAB.md.
- CI confirms Ubuntu 24.04 package availability only. It does not establish Samba AD provisioning, domain join, trust, helper semantics or MS-CHAPv2 integration.
- No runtime verifier, database migration, API, production directory join, credential change or production protocol enablement is authorized. PAP/Argon2id remains the sole production subscriber authentication method.


## Clean-host validation gate (2026-12-02)
- Added docs/UBUNTU_24_04_CLEAN_HOST_VALIDATION.md with fresh-host package installation, inventory, active-config check, staging TLS/API, controlled NAS test matrix, service recovery and sanitized evidence requirements.
- This runbook is not evidence that a target host has been tested. The clean-host and staging NAS gates remain pending until executed on the user's isolated staging host and results are reviewed.
- No production authentication, credentials, schema, directory join or protocol policy changed.


## Juniper MX adapter implementation (2026-12-04)
- Merged PR #16 (`c2bfd677aa19f17332904a4341b2c408f290f32f`) adding the initial read-only `JuniperJunosAdapter` for active subscriber inventory.
- CI run [47300251971](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/47300251971) passed all three jobs: unit/PostgreSQL/Ruff, Ubuntu 24.04 FreeRADIUS package validation and package-matched REST/PAP integration, and pinned FreeRADIUS REST/PAP integration.
- The adapter is mock/CI validated only. Exact XML fixture, least-privilege NETCONF login class, model/Junos release and live MX/BNG interoperability remain pending.

## Juniper MX adapter design (2026-12-04)
- Added `docs/JUNIPER_MX_READONLY_ADAPTER_DESIGN.md` based on Juniper's official `show subscribers` and NETCONF/Junos XML API documentation.
- Implemented an initial read-only `JuniperJunosAdapter` with fixed `get-subscribers` NETCONF RPC, mandatory known-host verification, tenant-scoped identity mapping, bounded XML/snapshot pagination, and mock tests. The optional `juniper-netconf` extra provides `ncclient`.
- Selected a fixed, read-only `get-subscribers` NETCONF RPC over SSH with host-key verification, tenant-scoped username mapping, bounded snapshots and no arbitrary RPC/CLI or configuration operations.
- Mock/CI validation, exact XML fixture validation, minimum login-class privilege validation, and live Juniper lab interoperability remain pending. Do not claim Junos release/model compatibility until validated.


## Frontend architecture decision (2026-12-04)
- Approved frontend direction: Next.js App Router, React, strict TypeScript, Tailwind CSS, shadcn/ui, TanStack Query, TanStack Table, TanStack Virtual, React Hook Form, Zod and Apache ECharts. Supporting quality tools: Storybook, Vitest, React Testing Library and Playwright.
- Added `docs/FRONTEND_ARCHITECTURE.md` defining application boundaries, rendering/data-fetching rules, security, scale, accessibility and implementation sequence.
- Added `docs/FRONTEND_SKILLS.md` defining the approved Anthropic, shadcn/ui and Vercel agent skill bundle and installation guidance.
- Expanded `docs/UI_UX_DESIGN_SYSTEM.md` with design tokens, component standards, chart accessibility and operational interaction rules.
- This is a documentation and architecture decision only. No frontend application, JavaScript dependencies, UI components or backend routes were created or changed. Frontend implementation remains sequenced after required backend API contracts are stable.
- The browser must use the authenticated operator API/BFF, HttpOnly operator session and existing CSRF contract. Tenant scope and authorization remain server-side. No service credentials or monitoring bearer tokens may enter browser bundles.
