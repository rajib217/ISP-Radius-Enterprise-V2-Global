# Release Readiness Task Tracker

> Living release tracker for ISP RADIUS Enterprise V2 Global. Keep this file current as implementation and validation progress is made. The detailed historical feature roadmap remains in [ROADMAP.md](docs/ROADMAP.md).

## Status policy

- `[ ]` Not complete.
- `[x]` Complete only when code/configuration exists, automated tests pass where applicable, and the required evidence is recorded.
- A CI pass is not proof of real-server, real-NAS, provider sandbox, or production interoperability.
- Keep external/physical validation tasks open until the required environment and sanitized evidence are available.
- Do not enable payment live mode or production RADIUS features while their explicit gates remain closed.

## Release milestones

1. **Staging candidate:** operator console core, BFF, installable API/database, clean Ubuntu 24.04 staging host, TLS, migration/backup recovery, and one real NAS PAP/accounting test.
2. **Production v1:** security review, load and recovery evidence, operational monitoring, certified payment providers, fiscal/billing decisions, and approved rollback/backup procedures.
3. **Enterprise expansion:** additional vendor drivers, HA/distributed deployment, richer portals, SaaS/OEM packaging and jurisdiction-specific finance features.

## P0: Required for a usable staging release

### Operator console and browser security
- [ ] Complete operator authentication and authorization integration for the frontend using server-side identity; no browser-held service/API credentials. Login, tenant selection, passkey/TOTP/recovery UI, session verification and CSRF-protected logout are implemented, with frontend contract tests and mocked Playwright browser coverage for password login, TOTP, logout and fail-closed session handling. Real PostgreSQL-backed staging E2E validation, expiry/revocation and cross-tenant denial evidence remain open.
  - Depends on: API session contract and same-origin reverse-proxy deployment.
  - Accept when: login, logout, expiry, MFA and permission denial work end-to-end; tenant context is derived server-side; cross-tenant access tests pass.
- [x] Implement the narrow server-side operator BFF endpoints in FastAPI for tenant-scoped monitoring and subscriber operations. Browser requests use same-origin `/operator/*` paths through the deployment reverse proxy; no separate Next.js catch-all proxy or browser-held upstream credential is required.
  - Accept when: protected endpoints derive tenant scope from the operator session, enforce explicit permissions, bound filters/pagination, and return browser-safe data. Remaining reverse-proxy/TLS staging validation is tracked below.
- [ ] Complete subscriber session dashboard: KPI summaries, online/stale/offline filters, search, NAS filter, pagination, refresh and data freshness. The route and manual refresh control are implemented; CI and staging verification remain release gates.
  - Accept when: real API data is rendered with tenant scoping, bounded pagination and clear freshness timestamps.
- [ ] Complete operator subscriber directory/detail read workflows. Tenant-scoped search, status filtering, pagination, contact/billing/audit views and manual refresh controls are implemented; verify CI, permission-denied states and staging behavior.
  - Accept when: subscriber data is isolated by tenant, restricted contact/billing views fail closed, and the UI clearly distinguishes unavailable data from empty records.
- [ ] Wire overview subscriber and online-session metrics to tenant-scoped APIs, with independent partial-failure handling and explicit unavailable states. Implementation and contract tests are present; CI and staging verification remain release gates.
- [ ] Add loading, empty, error, permission-denied, stale-data and responsive states.
  - Accept when: each state has component/integration coverage and keyboard navigation works for core flows.
- [ ] Complete WCAG 2.2 AA checks for core operator journeys.
  - Accept when: keyboard, focus, labels, contrast and screen-reader checks are documented and blocking issues fixed.
- [ ] Add frontend component/API integration tests, including tenant-isolation and authorization denial.
  - Accept when: CI runs deterministic tests and fails on unauthorized/cross-tenant data access.

### Subscriber/customer portal
- [ ] Define and implement the minimum subscriber portal journeys: account/profile, service status, session/usage view, invoices, payments, receipts and support/contact.
  - Accept when: all exposed data is tenant/subscriber scoped and every write action has authorization, CSRF and audit coverage.
- [ ] Implement customer-facing invoice/payment/receipt presentation and statement access.
  - Accept when: values match immutable backend financial records and access-control tests pass.
- [ ] Add secure password/account recovery and notification preferences where in release scope.
  - Accept when: token expiry, replay protection, abuse controls and audit evidence are tested.

### Real-server deployment and recovery
- [ ] Execute the clean Ubuntu Server 24.04 LTS amd64 validation runbook on a fresh staging host.
  - Accept when: sanitized OS/package/configuration evidence and all runbook outcomes are reviewed.
- [ ] Prove PostgreSQL provisioning, separate migrator/runtime roles, migrations and least-privilege grants on the staging host.
  - Accept when: runtime role cannot perform schema/migration-owner operations and application health checks pass.
- [ ] Complete deployment upgrade and rollback behavior, including release artifacts and Python dependency/venv compatibility.
  - Accept when: upgrade and rollback are rehearsed on staging without losing configuration, secrets or data.
- [ ] Add and rehearse PostgreSQL backup, restore and point-in-time recovery procedures appropriate to the selected hosting profile.
  - Accept when: restore is performed on an isolated target and integrity/application checks pass.
- [ ] Validate reverse proxy, public TLS, certificate renewal, trusted proxy headers, firewall and secret-file permissions.
  - Accept when: external HTTPS works, insecure public HTTP is rejected, and secrets are not exposed in logs or source.
- [ ] Validate systemd service restart, boot recovery, worker supervision and operational runbooks.
  - Accept when: controlled failures recover as documented and health/readiness endpoints reflect actual dependencies.

### RADIUS and first NAS
- [ ] Complete controlled PAP accept/reject against a real staging NAS/BNG and the staging API over verified TLS.
- [ ] Verify Accounting Start, Interim-Update and Stop end-to-end, including duplicate/out-of-order event handling and session projection.
- [ ] Verify API outage and TLS/certificate failure behavior is fail-closed for authentication and safely handled for accounting.
- [ ] Verify CoA/Disconnect request lifecycle, actual NAS response and audit trail; never equate queued commands with completed NAS actions.
- [ ] Record exact vendor/model/firmware/RouterOS/Junos version, configuration profile and sanitized packet/log evidence.
- [ ] Complete CHAP/MS-CHAPv2/EAP policy decision and protocol support/rejection tests for the initial release; do not advertise unsupported methods.

## P1: Production v1 gates

### Security, reliability and scale
- [ ] Complete independent security review of API, frontend/BFF, authentication, MFA, tenant isolation, RADIUS, payment callbacks and deployment.
- [ ] Review secrets/KMS lifecycle, credential rotation, key separation, backup encryption and incident response.
- [ ] Establish production monitoring, alert thresholds, dashboards, SLOs and actionable runbooks for API, database, workers, RADIUS and payment reconciliation.
- [ ] Run representative load, soak, concurrency and failure-injection tests for the target subscriber/session scale.
- [ ] Define and test HA/failover profiles, database recovery objectives and worker recovery.
- [ ] Complete disaster-recovery exercise and document RPO/RTO evidence.
- [ ] Approve release, migration, rollback, security-update and FreeRADIUS package pinning policies.

### Vendor interoperability
- [ ] Validate MikroTik RouterOS CHR/hardware live interoperability and publish a tested version matrix.
- [ ] Validate Juniper MX/BNG XML fixtures, least-privilege NETCONF and live interoperability for named model/Junos versions.
- [ ] Implement Huawei BNG read-only subscriber inventory against a verified model/release-specific interface.
- [ ] Validate Huawei BNG/OLT model, VRP release, board, YANG revision and MIB compatibility in a controlled lab.
- [ ] Implement OLT SDK and separate vendor drivers only against verified APIs/MIBs/firmware.
- [ ] Define IPv6/IPoE and any additional AAA method support with explicit capability and interoperability tests.

### Payments and finance
- [ ] Complete official SSLCommerz sandbox certification, timeout/lost-IPN recovery, reconciliation runbook and authorized production approval.
- [ ] Complete authorized bKash merchant sandbox certification, callback/lost-response recovery and finance/security/operations signoff.
- [ ] Complete eligible-merchant Stripe test-mode certification, webhook/reconciliation recovery and security/finance/operations signoff.
- [ ] Keep all provider live-mode gates disabled until provider-specific evidence and explicit approval exist.
- [ ] Add provider-query and risk-review idempotency integration tests, including canonical payment processor handoff.
- [ ] Implement and validate provider-specific external refund/payout execution where supported.
- [ ] Complete tax/VAT treatment, taxed invoices, tax adjustments, settled-invoice correction, excess-credit liability and statutory fiscal receipt requirements for target jurisdiction.
- [ ] Complete authorized accounting posting-profile setup workflow.
- [ ] Extend bank reconciliation for required bank formats, fees, suspense, partial matching, FX and opening/closing balance controls.
- [ ] Complete period reopen controls, tax/VAT, FX and statutory reporting where required.

### Customer communications and commercial operations
- [ ] Configure and test production Bangladesh SMS provider contract and delivery behavior.
- [ ] Configure and test production SMTP delivery, bounce/failure handling and security notifications.
- [ ] Implement tenant branding, email/SMS templates, scheduled delivery and delivery audit/history.
- [ ] Implement thermal-printer receipt layouts and required tax/fiscal receipt formats.
- [ ] Complete PDF/XLSX export and scheduled delivery requirements for agreed reports.
- [ ] Complete subscriber statement delivery and customer-facing presentation.

## P2: Enterprise and SaaS expansion

- [ ] Define tenant onboarding/provisioning, tenant lifecycle and operational support workflows.
- [ ] Define licensing, subscription plans, tenant packaging and entitlement enforcement.
- [ ] Implement white-label/OEM branding and deployment profiles.
- [ ] Define distributed/multi-region architecture, tenant isolation boundaries and data residency controls.
- [ ] Expand vendor adapters and verified model/firmware compatibility coverage.
- [ ] Add advanced network, billing, accounting and operational analytics based on validated data.
- [ ] Define staff portal and external integration contracts beyond the initial release scope.

## Cross-cutting acceptance checklist

For every release-bound feature:
- [ ] API contract and authorization documented.
- [ ] Tenant isolation and negative authorization tests included.
- [ ] Database migration and rollback/forward-compatibility reviewed where applicable.
- [ ] Unit, integration and relevant security tests pass.
- [ ] Logs, metrics, audit events and operational failure behavior reviewed.
- [ ] User/operator documentation and deployment notes updated.
- [ ] CI evidence recorded against the exact commit.
- [ ] Real environment evidence recorded separately from CI evidence.

## Current verified baseline

- Active implementation branch: `feature/frontend-foundation`.
- PR #136 is open and draft. Merge is authorized by the project owner once the exact latest PR head has all required CI checks green and the PR is mergeable.
- Previously verified commit `3b9d2f5a` had successful PR and push workflow runs, each with the four required jobs: test, Ubuntu 24.04 RADIUS packages, frontend quality and FreeRADIUS REST integration.
- Re-check the exact PR head and CI after every new commit. The above is historical evidence, not a claim about a later commit.
- Existing backend, finance and deployment capabilities are tracked in [ROADMAP.md](docs/ROADMAP.md); this tracker deliberately leaves real-host, real-device and provider certification gates open until evidence exists.

## Working order

1. Finish and validate the operator BFF/authentication boundary.
2. Complete the session dashboard and frontend integration tests.
3. Build the minimum subscriber portal against existing APIs.
4. Close installer/upgrade/rollback and clean-host staging gaps.
5. Run first real NAS PAP/accounting interoperability.
6. Close security, load, backup/restore and operational readiness.
7. Complete provider certification and jurisdiction-specific finance gates.
8. Prepare and approve a production release candidate.

Update this file in the same change as meaningful implementation milestones. Do not mark external validation complete based only on code or CI.
