# Roadmap

## Phase 0: Foundation and V1 audit
- [x] Establish V2 repository, architecture rules, coding standards and CI.
- [x] Inspect V1 source, schema, RADIUS configuration, NAS/OLT modules, installer and tests.
- [x] Build an initial feature map and migration compatibility matrix.

## Phase 1: Domain and data foundation
- [x] Tenant, subscriber, service-plan and NAS domain foundations.
- [x] Versioned database migrations and repository layer for current implemented domains.
- [x] Private API baseline and monitoring service-token authentication.
- [x] Human operator identity, secure login/session lifecycle, tenant membership and RBAC.
- [x] Centralized audit identity and privileged-action audit coverage.
- [x] Centralized operator RBAC dependencies and explicit role permission matrix for implemented operator APIs.

## Phase 2: AAA core
- [x] Idempotent accounting ingestion and transactional session projection.
- [x] Usage-delta metering evidence.
- [x] CoA/Disconnect command outbox, worker leasing/retry and RFC 5176 UDP transport.
- [x] Read-only tenant-scoped subscriber session monitoring API.
- [x] Pluggable authentication dispatcher with PAP-only production registration and fail-closed unsupported-method handling.
- [ ] CHAP/MS-CHAPv2/EAP support according to the selected deployment and security model.
- [x] Document MS-CHAPv2 verifier threat model, architecture options, security controls and release gates; keep production MS-CHAPv2 disabled.
- [x] Document external-verifier POC scope, tenant-safe identity contract, package compatibility inventory and security acceptance criteria.
- [x] Select Ubuntu Server 24.04 LTS (Noble) amd64 as the sole initial supported server baseline; other OS releases/architectures remain unsupported pending separate validation.
- [x] Add Ubuntu 24.04 amd64 CI package smoke test for FreeRADIUS, `freeradius-rest`, Samba/winbind, active-config validation and package-version evidence.
- [ ] Execute [the clean Ubuntu 24.04 host validation runbook](UBUNTU_24_04_CLEAN_HOST_VALIDATION.md), including native package/config checks, staging API TLS, controlled PAP accept/reject, CHAP/MS-CHAPv2/EAP rejection, accounting, API-outage fail-closed behavior and a staging NAS test; then approve the package/security-update pinning policy.
- [ ] Prove tenant-safe mapped-principal handoff in an isolated Samba AD lab with two independent synthetic authorities and no trust relationship.
- [ ] Non-production Samba AD external-verifier POC with RFC 2759 vectors, fail-closed tests, MPPE validation where required, and load measurements. Do not start until clean target-host and safe principal-handoff gates pass.
- [x] PostgreSQL-backed API rate limiting and operational abuse controls for operator and RADIUS endpoints.
- [ ] Complete clean Ubuntu 24.04 target-host configuration validation and live staging NAS interoperability before any production rollout.
- [x] Add a version-checked FreeRADIUS 3.2.x active-configuration validation command with automated command/exit-code tests.
- [x] Add a versioned protocol capability contract and representative PAP, CHAP, MS-CHAPv2 and EAP request-attribute fixtures.
- [x] Add and pass a containerized FreeRADIUS 3.2.11 REST/PAP integration test covering config parsing, PAP accept/reject, unsupported-method rejection and accounting Start forwarding.

### SSLCommerz production-boundary hardening
- [x] Pin checkout redirects to the exact sandbox/live merchant host and standard HTTPS port.
- [x] Bound IPN bodies while streaming to 32 KiB, including chunked requests without Content-Length.
- [x] Bound operator checkout JSON to 1 KiB and add regression tests for oversized bodies and environment-crossing redirects.
- [ ] Complete official SSLCommerz sandbox certification and obtain production approval.

## bKash gateway
- [x] Add tenant-scoped Tokenized Checkout reservations bound to merchant credentials and verified subscriber contacts.
- [x] Add encrypted access/refresh token cache with cross-worker advisory-lock and lease fencing.
- [x] Require server-side Execute/Query reconciliation; browser returns never confirm settlement.
- [ ] Complete authorized merchant sandbox certification, callback/lost-response testing and finance/security/operations signoff before live activation.

## Stripe gateway
- [x] Add tenant-scoped hosted Checkout reservations, credential-version binding and verified-contact provenance.
- [x] Add signed raw-body webhook verification and canonical verified-event processor handoff.
- [ ] Complete eligible-merchant test-mode certification and security/finance/operations signoff before any live activation.

## Payment gateway reconciliation
- [x] Add durable tenant-scoped reconciliation jobs with fenced leases and append-only attempts.
- [x] Add provider-filtered claims and immutable server-owned adapter registry to prevent cross-provider job consumption.
- [x] Add server-owned SSLCommerz registry composition, guarded worker CLI, KMS startup validation and private-by-default metrics.
- [x] Validate duplicate enqueue, tenant binding, simultaneous `SKIP LOCKED` leases, provider-scoped expired-lease recovery and fencing with migration-backed PostgreSQL integration tests (PR #123).
- [ ] Add provider-query idempotency and risk-review idempotency integration tests, including canonical payment processor handoff.
- [x] Implement server-owned Stripe and bKash authoritative reconciliation adapters with exact-provider leasing, canonical verified-event handoff and default-off live gates.
- [ ] Complete official Stripe (eligible merchant only) and bKash sandbox interoperability, evidence review and security/finance/operations approval before enabling either provider.
- [ ] Complete provider sandbox certification, operational signoff, and explicit production enablement per provider.

## Phase 3: Operator console foundation
- [ ] Implement server-side operator authentication and authorization before browser access to tenant data.
- [ ] Add a server-side backend-for-frontend (BFF); service credentials remain server-side and are never bundled into JavaScript.
- [x] Add secure cookies, CSRF protection, session expiry, logout and login abuse controls.
- [ ] Build the subscriber session dashboard: summary KPIs, online/stale/offline filters, search, NAS filter, pagination, refresh and explicit data freshness.
- [ ] Add loading, empty, error, permission-denied and responsive states; test keyboard access and WCAG 2.2 AA core flows.
- [ ] Add component and API integration tests with tenant-isolation coverage.

## Phase 4: Vendor adapters
- [x] Define executable read-only adapter contract v1: typed errors, tenant/correlation context, bounded session inventory and explicit capability checks.
- [x] Implement and merge MikroTik RouterOS read-only PPP active-session inventory driver with mock tests and CI validation (PR #14). Live RouterOS CHR/hardware compatibility evidence remains pending.
- [x] MikroTik RouterOS read-only PPP active-session inventory adapter implementation and mock CI.
- [ ] MikroTik RouterOS CHR/hardware live interoperability test and version compatibility matrix.
- [x] Implement and merge Juniper MX BNG read-only subscriber inventory adapter and mock tests using the fixed NETCONF `get-subscribers` RPC (PR #16). Mock/CI validation passed; live-device gates remain open.
- [ ] Validate Juniper XML fixtures, least-privilege NETCONF access, and live MX/BNG interoperability for an explicitly recorded model and Junos release.
- [ ] Huawei BNG read-only active-subscriber inventory adapter, using only a verified model/release-specific operational interface (NETCONF/YANG or a fixed read-only CLI profile where NETCONF is unavailable).
- [x] Define Huawei OLT read-only ONU/ONT, PON-port, optical-metrics and alarm architecture (PR #17) and a separate capability-gated device-inventory contract v1. Model/release-specific YANG/MIB drivers and live hardware validation remain pending.
- [ ] Validate Huawei BNG/OLT model, VRP release, board, YANG revision and MIB compatibility against controlled lab devices.
- [ ] OLT adapter SDK and separate vendor drivers based on verified APIs/MIBs/firmware.

## Phase 5: Billing, operations and commercial readiness
- [x] Document invoice, payment allocation, receipt, refund and double-entry workflow requirements in `docs/BILLING_FINANCIAL_WORKFLOWS.md` (PR #21).
- [x] Harden the existing journal schema and database invariants (migration 0028 merged after PostgreSQL integration, FreeRADIUS and Ubuntu 24.04 CI passed).
- [x] Implement invoice lifecycle, immutable invoice lines and issue snapshots (PR #23, CI run #618).
- [x] Implement payment intake, verified/idempotent gateway callbacks and manual payment controls (PR #24, CI run #653).
- [x] Implement concurrent-safe payment allocation, customer-credit balances and partial allocation reversals (PR #26, CI run #702).
- [x] Implement immutable refund recording against unallocated customer credit (PR #27, CI run #742).
- [x] Implement credit notes against outstanding tax-free invoices (PR #28, CI run #767).
- [x] Implement debit notes against issued tax-free invoices (PR #29, CI run #791).
- [x] Implement immutable payment/refund receipts (PR #30, CI run #819).
- [x] Implement bank statement import, matching and reconciliation (PR #31, CI run #47526801823).
- [x] Implement read-only trial balance, general ledger and income statement reports (PR #34; CI run #939).
- [ ] HA/failover profiles, observability, backup/restore and upgrade/rollback.
- [ ] Customer/staff portals, integrations and reporting.
- [ ] Licensing, tenant packaging, white-label/OEM and on-prem deployment profiles.

## Release gates
No phase is complete from documentation alone. Each phase requires code, automated tests, security review, deployment instructions and demonstrated recovery behavior. Never expose service credentials in browser bundles. Never represent an enqueued CoA/Disconnect command as a completed NAS operation until a verified response is recorded.


### Samba AD lab decision
- [x] Select Samba AD as the first isolated non-production authority; defer Windows AD compatibility to a separate validation phase.
- [x] Document isolated two-authority topology, synthetic identity fixtures, package evidence, helper research gates, tenant-isolation acceptance tests and cleanup in `docs/SAMBA_AD_ISOLATED_VERIFIER_LAB.md`.
- [ ] Provision and validate the disposable lab only after the clean Ubuntu 24.04 target-host and live PAP/NAS validation gate is complete.


### Clean target-host validation
- [x] Document the reproducible fresh-host package, configuration, TLS, NAS interoperability, service-recovery and evidence checklist in `docs/UBUNTU_24_04_CLEAN_HOST_VALIDATION.md`.
- [ ] Execute the runbook on a clean Ubuntu Server 24.04 LTS amd64 staging host and review sanitized evidence. Documentation and CI are not substitutes for this target-host test.


### Invoice Engine v1 (merged PR #23, CI green)
- [x] Tenant-scoped invoice draft and line schema with request-digest idempotency.
- [x] Per-tenant/year atomic invoice numbering and immutable issued invoice snapshots.
- [x] Decimal-only line calculations and PostgreSQL issue-total validation.
- [x] Tenant/currency ledger posting profiles and atomic invoice-to-journal posting.
- [x] Operator draft, issue, detail and paginated list API routes with existing session/RBAC/CSRF protections.
- [x] PostgreSQL integration and unit CI green; all three required CI jobs passed on run #618.
- [ ] Configure posting profiles through an authorized accounting setup workflow.
- [x] Implement payment intake, allocation, customer-credit balances, refunds, credit notes and debit notes as separate subsequent milestones (PRs #24, #26, #27, #28 and #29).
- [x] Complete payment/refund receipts (PR #30).
- [ ] Complete bank statement import, matching and reconciliation (implementation under review).


### Payment Intake v1 (merged PR #24, CI green)
- [x] Migration 0030 for tenant-scoped payment records, intents, gateway event receipts and posting profiles.
- [x] Decimal-safe manual payment posting and idempotency service.
- [x] Provider-neutral verified gateway event contract, server-owned tenant/provider registry and replay-safe event processor.
- [x] Operator manual-payment, payment-intent, list/detail and signed webhook API routes.
- [x] PostgreSQL integration, security and Ruff CI green; all three required jobs passed on run #653.
- [ ] Register and validate exact provider adapters, signatures, replay windows and sandbox interoperability.
- [ ] Implement payment allocation and customer-credit application as the next separate milestone.


### Payment Allocation and Reversal v1 (merged PR #26, CI green)
- [x] Migration 0031 for immutable tenant-scoped allocations and append-only partial reversals.
- [x] Tenant-scoped allocation/reversal services with idempotency and payment-then-invoice row locking.
- [x] Ledger posting for customer-credit application and compensating allocation reversals.
- [x] Database triggers for over-allocation, currency/subscriber mismatch, source-account mapping and over-reversal protection.
- [x] Operator APIs for allocation, reversal, payment credit balance, invoice outstanding and allocation history.
- [x] PostgreSQL integration/concurrency, FreeRADIUS REST, Ubuntu 24.04 package and Ruff CI passed on run #702.

### Refund Recording v1 (merged PR #27, CI green)
- [x] Migration 0032 for immutable tenant-scoped refund records and append-only history.
- [x] Refund service records already-paid refunds only against unallocated customer credit.
- [x] Compensating refund journal derives original settlement and customer-credit accounts from the payment source journal.
- [x] PostgreSQL triggers independently check refund limits and prevent refunded credit from being allocated again.
- [x] Operator API for manual refund recording and paginated refund history, with session/RBAC/CSRF/origin/audit controls.
- [x] PostgreSQL integration/concurrency, FreeRADIUS REST, Ubuntu 24.04 package and Ruff CI passed on run #742.
- [x] Dual-control refund approval requests, amount reservations, independent MFA-verified decisions and approval-bound recording (PR #49 merged; CI run 48808230319 passed).
- [ ] Provider-specific external refund APIs and payout execution remain separate release gates.

### Credit Note v1 (merged PR #28, CI green)
- [x] Migration 0033 for immutable tenant-scoped credit notes and tenant/year numbering.
- [x] Credit-note service posts a compensating journal using the original invoice revenue and receivable accounts.
- [x] Restrict credit notes to outstanding, issued, tax-free invoices; require explicit allocation reversal before crediting paid value.
- [x] Invoice outstanding service and payment-allocation service subtract credit notes; database trigger independently blocks over-allocation.
- [x] Operator API for credit-note issue and paginated history with existing session/RBAC/CSRF/origin/audit controls.
- [x] PostgreSQL integration/concurrency, FreeRADIUS REST, Ubuntu 24.04 package and Ruff CI passed on run #767.
- [ ] Tax treatment and excess-credit liability remain separate milestones.

### Debit Note v1 (merged PR #29, CI green)
- [x] Migration 0034 for immutable tenant-scoped debit notes and tenant/year numbering.
- [x] Debit-note service posts a balanced journal using original invoice receivable and revenue accounts.
- [x] Invoice outstanding and allocation guards include debit notes and credit notes.
- [x] Credit-note limits include prior debit notes, preventing over-credit against adjusted receivables.
- [x] Operator API for debit-note issue and paginated history with existing session/RBAC/CSRF/origin/audit controls.
- [x] PostgreSQL integration, FreeRADIUS REST, Ubuntu 24.04 package and Ruff CI passed on run #791.
- [ ] Taxed invoices and tax adjustments remain separate milestones.

### Payment and Refund Receipts v1 (merged PR #30, CI green)
- [x] Migration 0035 for immutable tenant-scoped receipts and tenant/year numbering.
- [x] Payment and refund receipt services with source-row locking and idempotent reissue.
- [x] Source-event, subscriber/payer, amount, currency, channel, provider/external transaction ID, reference, reason and posted-journal snapshots.
- [x] Database source-verification and append-only triggers.
- [x] Operator issue/reprint APIs with billing RBAC, CSRF/origin checks and audit events.
- [x] PostgreSQL integration, FreeRADIUS REST, Ubuntu 24.04 package and Ruff CI passed on run #819.
- [x] Server-rendered, tenant-scoped receipt PDF endpoint from immutable snapshots (Receipt PDF v1; implementation under review).
- [ ] Email/SMS delivery, tenant branding, thermal-printer templates and tax/fiscal receipt compliance remain separate milestones.

### Bank Statement Reconciliation v1 (merged PR #31, CI green)
- [x] Migration 0036 for immutable statement batches/lines, current matches and append-only match events.
- [x] Canonical CSV parser with file-digest idempotency, single-currency and bounded row/file sizes.
- [x] Exact auto-match for posted payment/refund journals and operator-reviewed manual matching.
- [x] Append-only match/unmatch history, serialized batch close and immutable reconciled statements.
- [x] Reconciliation report and operator APIs with billing RBAC, CSRF/origin checks and audit events.
- [x] PostgreSQL integration, FreeRADIUS REST, Ubuntu 24.04 package and Ruff CI passed on run #47526801823.
- [ ] Bank-specific formats, fees, suspense entries, partial matching, FX, direct bank APIs and opening/closing balance reconciliation remain separate milestones.

### Accounting Reports v1 (merged PR #34, CI green)
- [x] Implement tenant-scoped trial balance, general ledger account activity and income statement from posted/reversed journal history.
- [x] Preserve historical accounting effects when an original posted journal is later reversed; include the linked reversal without double-counting.
- [x] Keep each currency separate and use tenant timezone for report date boundaries.
- [x] Add read-only billing APIs, pagination, integration tests and API documentation; 446 tests passed and Ruff passed on CI run #939.

### Accounting Configuration v1 (merged PR #35, CI green)
- [x] Implement tenant-scoped chart-of-accounts list/create and safe metadata updates.
- [x] Configure invoice posting profiles with active asset receivable, revenue and optional liability tax accounts.
- [x] Configure payment posting profiles with active asset settlement and liability customer-credit accounts per currency/channel.
- [x] Enforce immutable account identity/type/currency, account type/currency compatibility, audit events and tenant isolation.
- [x] Add operator APIs, PostgreSQL integration tests and configuration API documentation; 463 tests passed and Ruff passed on CI run #962.

### Fiscal Period Close and Trial Balance v1 (merged PR #37, CI run #977 green)
- [x] Migration 0037 for immutable tenant-scoped fiscal closures and per-currency trial-balance snapshots.
- [x] Completed tenant-local date ranges, non-overlap, draft-journal and open-statement-batch close guards.
- [x] Database tenant-row locking to serialize period close against journal and statement-batch writes.
- [x] Block journal creation/posting in closed periods while permitting linked reversals posted in an open period.
- [x] Live and immutable snapshot trial-balance services and authenticated operator APIs.
- [x] PostgreSQL integration/concurrency, FreeRADIUS REST, Ubuntu 24.04 package and Ruff CI passed all required jobs.
- [ ] Period reopen, tax/VAT, FX and statutory reporting remain separate milestones. Optional closing entries and retained-earnings roll-forward are implemented in the section below; cash-flow reporting is implemented in PR #41.

### Balance Sheet Report v1 (merged PR #36, CI run #972 green)
- [x] Implement tenant-scoped balance sheet as of a tenant-local date.
- [x] Present assets, liabilities and equity by account and currency.
- [x] Include cumulative unclosed earnings derived from posted/reversed revenue and expense journals.
- [x] Assert the balance sheet equation by currency and preserve reversal history.
- [x] Add the read-only operator API, PostgreSQL integration tests and API documentation; all three required CI jobs passed.


### Fiscal Period Closing Entries v1 (merged PR #39, CI run #997 green)
- [x] Add tenant/currency retained-earnings account profiles with tenant, equity-type, currency and active-account validation.
- [x] Generate balanced per-currency closing journals before immutable period snapshots are captured.
- [x] Preserve income-statement results by excluding closing journals and linked reversals while retaining full general-ledger audit history.
- [x] Keep closing opt-in and reject retroactive changes to periods closed without the option.
- [x] PostgreSQL integration, API contract, migration, Ruff, FreeRADIUS REST/PAP and Ubuntu 24.04 package validation passed. Test suite: 469 passed, 1 warning.


### Cash Flow Statement v1 (merged PR #41, CI green)
- [x] Add tenant-scoped, effective-dated cash-equivalent and operating/investing/financing account classifications.
- [x] Implement a currency-separated direct-method report with opening balance, activity totals and ledger closing-balance reconciliation.
- [x] Preserve posted/reversed journal history, exclude internal cash transfers and expose unclassified cash movement.
- [x] Add read-only operator report API, account-profile APIs, PostgreSQL integration coverage and API documentation.
- [x] Migration, Ruff, FreeRADIUS REST/PAP and Ubuntu 24.04 package validation passed; 471 tests passed and PR #41 merged.


### Accounts Receivable Aging Report v1 (merged PR #43, CI green)
- [x] Calculate invoice-level outstanding balances as of a tenant-local inclusive date using issued invoices, debit/credit notes, payment allocations and allocation reversals.
- [x] Provide current, 1-30, 31-60, 61-90 and 91+ day overdue buckets, paginated invoice detail and per-currency totals.
- [x] Add a read-only operator API, unit boundary tests, PostgreSQL historical-cutoff integration coverage and API documentation.
- [x] PostgreSQL integration, Ruff, FreeRADIUS REST/PAP and Ubuntu 24.04 package validation passed in CI run #48481676255; PR #43 merged.



### Ledger Journal Read API v1 (merged PR #45, CI green)
- [x] Add a tenant-scoped read-only journal list with inclusive tenant-local date, status, currency and reference filters plus bounded pagination.
- [x] Add journal detail with immutable ordered lines, account metadata and debit/credit totals.
- [x] Exclude draft journals and enforce tenant scope using the authenticated operator principal.
- [x] Add API contract, unit filter tests and PostgreSQL integration coverage.
- [x] PostgreSQL integration, Ruff, FreeRADIUS REST/PAP and Ubuntu 24.04 package validation passed on CI run #48511994571; PR #45 merged as commit `97621995564cd30ee9dbc496c26ab537669f4bcb`.


### Receipt PDF v1 (merged PR #47, CI green)
- [x] Add deterministic A4 PDF rendering for payment and refund receipt snapshots.
- [x] Add authenticated `GET /operator/receipts/{receipt_id}/pdf` with tenant scoping and billing read permission.
- [x] Return PDF with no-store and nosniff headers; render escaped snapshot values without changing financial records.
- [x] Explicitly label the document as a receipt record reproduction, not a tax invoice or jurisdiction-specific fiscal receipt.
- [x] Add renderer and API tests for payment/refund output, PDF response headers and cross-tenant not-found behavior.
- [x] Merge PR #47 as commit `8b259a2b0117f86625f273bfe248241b2cccab32`; all three required CI checks passed on exact head `b0ca37014217e6b63145fcf554a8bb11f33a74a4`.
- [ ] Email/SMS delivery, tenant branding, printer-specific templates and tax/fiscal compliance remain separate milestones.


### Controlled Invoice Voiding v1 (merged PR #51, CI green)
- [x] Add migration 0041 with a terminal void state and append-only invoice void event history.
- [x] Allow voiding only for issued invoices with no payment-allocation history and no credit/debit notes; any prior allocation blocks voiding, including reversed allocations.
- [x] Serialize voiding against payment allocations and invoice adjustments using the invoice row lock and database guards.
- [x] Create an exact account/currency/amount journal reversal, mark the original journal reversed and post the linked reversal atomically.
- [x] Add tenant-scoped idempotent service and MFA-protected operator endpoint requiring recent MFA within 10 minutes.
- [x] Preserve invoice number, issued snapshots, line items and original journal history; expose void status and metadata in invoice list/detail.
- [x] PostgreSQL integration tests cover reversal integrity, immutable event history, idempotent replay/conflict, void filtering and settlement blocking. All three required CI jobs passed on run [48834517935](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48834517935); PR #51 merged as commit `31a0eb0ad944379311d151b216733594246b2e4c`.
- [ ] Tax/VAT treatment, settled invoice correction, refunds and statutory fiscal receipts remain separate workflows.


### Subscriber Account Statement v1 (merged PR #53, CI green)
- [x] Add tenant-scoped, read-only subscriber AR statement API with tenant-local inclusive date boundaries and opening balance.
- [x] Derive statement movements from immutable invoice issue/void, debit/credit note, payment allocation and allocation reversal events.
- [x] Calculate per-currency debit/credit totals, closing balances and full-period running balances before pagination.
- [x] Preserve voided invoice history as the original debit plus a separate void credit; exclude refunds and unallocated customer credit from AR.
- [x] Add PostgreSQL integration coverage and API contract documentation. All three required CI jobs passed on exact PR head 1c569489d047c25790024efdefd317893832d998 (run [48835492742](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48835492742)); merged as commit c3c3c82fdf91266368750a0170b9a9e977152bd4.
- [ ] PDF/export formats, customer portal presentation and statement delivery remain separate milestones.


### Subscriber Account Statement PDF v1 (merged PR #55, CI green)
- [x] Add deterministic A4 landscape PDF export for the tenant-scoped subscriber accounts-receivable statement.
- [x] Reuse the JSON statement service and tenant-local date semantics; preserve currency-separated opening, debit, credit and closing balances with transaction running balances.
- [x] Escape untrusted text, return safe PDF attachment headers and keep export read-only.
- [x] Enforce a 500-transaction export limit with HTTP 422 instead of silently truncating a financial statement.
- [x] Renderer/API tests and API contract update merged. All three required CI jobs passed on exact PR head `c08ebce8aa597f58bd949454434f5786d909ca32` in run [48842555869](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48842555869).
- [ ] Email delivery, tenant branding, thermal-printer layouts and statutory/tax statement compliance remain separate milestones.


### Immutable Invoice PDF v1 (merged PR #57)
- [x] Add deterministic A4 invoice PDF export from immutable issued-invoice snapshots.
- [x] Add tenant-scoped `GET /operator/invoices/{invoice_id}/pdf` with `invoices:read` authorization.
- [x] Include invoice and subscriber snapshots, ordered line items, issue/due dates, service period and monetary totals.
- [x] Keep voided invoices printable with a clear VOID status and reason; reject draft invoices.
- [x] Escape untrusted text and return safe PDF attachment headers; generation is read-only.
- [x] PostgreSQL integration/Ruff, FreeRADIUS REST/PAP and Ubuntu 24.04 package validation passed on exact PR head `7036b087e93563537bab75ff5cd245614d1380bf` in CI run [48973068954](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48973068954).
- [ ] Tenant branding, email delivery, fiscal/tax compliance and jurisdiction-specific invoice formats remain separate milestones.


### Credit Note PDF v1 (merged PR #59, CI green)
- [x] Add deterministic A4 PDF rendering from immutable issued credit-note records, including source invoice and subscriber context.
- [x] Add tenant-scoped `GET /operator/credit-notes/{credit_note_id}/pdf` with `invoices:read` authorization; load the credit note and source invoice under the authenticated tenant.
- [x] Escape untrusted text, return safe PDF attachment headers and keep rendering read-only.
- [x] Add renderer/API tests for PDF output, response headers and cross-tenant not-found behavior; document the endpoint in `docs/INVOICE_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `5a2ab24eaadcd07bc620c173bdb0cb64752cd7cb` in CI run [48993330143](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48993330143); merged as commit `db515e1a457b1516210ff3b66d171fc733b64f3b`.
- [ ] Tax/fiscal compliance, tenant branding, email delivery and jurisdiction-specific formats remain separate milestones.


### Debit Note PDF v1 (merged PR #61, CI green)
- [x] Add deterministic A4 PDF rendering from immutable issued debit-note records, including source invoice and subscriber context.
- [x] Add tenant-scoped `GET /operator/debit-notes/{debit_note_id}/pdf` with `invoices:read` authorization; load both note and source invoice under the authenticated tenant.
- [x] Escape untrusted text, return safe attachment headers and keep rendering read-only.
- [x] Add renderer/API tests for PDF output, optional context, response headers and cross-tenant not-found behavior; document the endpoint in `docs/DEBIT_NOTE_API_V1.md` and `docs/INVOICE_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `d806c6b6e891bc5b0b12eb3516044430609a7de8` in CI run [48994263683](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48994263683); merged as commit `b0569d297f057b006bbad69dd7d6067c48b599ff`.
- [ ] Tax/fiscal compliance, tenant branding, email delivery and jurisdiction-specific formats remain separate milestones.


### Accounts Receivable Aging CSV Export v1 (merged PR #63, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/accounts-receivable-aging.csv` using the existing historical as-of aging service and `billing:read` permission.
- [x] Export invoice/subscriber snapshots, dates, currency-separated amounts, outstanding balance, days overdue and aging bucket.
- [x] Enforce a 500-invoice hard cap with HTTP 422 rather than silently truncating; escape spreadsheet-formula-leading untrusted text and return safe no-store CSV headers.
- [x] Add API tests for CSV content, tenant derivation, formula-injection protection, missing tenant and export cap; update `docs/AR_AGING_REPORT_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `d29689252fe3d80f6359c77ffe878d267dbd6acf` in CI run [49003139647](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49003139647); merged as commit `4c258c172e1263891114ce47d59f32414deb3912`.


### Accounts Receivable Aging PDF Export v1 (merged PR #65, CI green)
- [x] Add deterministic multi-page A4 landscape PDF export from the existing historical as-of AR aging report.
- [x] Add tenant-scoped `GET /operator/reports/accounting/accounts-receivable-aging.pdf` with `billing:read` authorization.
- [x] Include invoice-level outstanding details and per-currency aging summaries; never combine currencies or perform FX conversion.
- [x] Enforce the 500-invoice hard cap with HTTP 422 rather than silently truncating; escape untrusted text and return safe no-store PDF headers.
- [x] Add renderer/API tests and document the endpoint in `docs/AR_AGING_REPORT_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `e04c2b5b99583e716e10d81ee19199775972ad39` in CI run [49004391857](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49004391857); merged as commit `c46126b17dbaf0d19f20abd6ac71550324a38612`.
- [ ] Tenant branding, scheduled delivery and statutory/tax compliance remain separate milestones.


### Balance Sheet CSV Export v1 (merged PR #67, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/balance-sheet.csv` using the existing historical as-of balance-sheet calculation and `billing:read` authorization.
- [x] Export asset, liability and equity account details plus one balance-summary row per currency, including unclosed accumulated earnings and balance difference.
- [x] Preserve currency separation, escape spreadsheet-formula-leading untrusted text and return safe no-store CSV attachment headers.
- [x] Enforce a 500-account hard cap with HTTP 422 rather than silently truncating; retain the complete JSON endpoint for larger reports.
- [x] Add API tests and update the balance-sheet, accounting-reports and AR-aging API contracts.
- [x] All three required CI jobs passed on exact PR head `fd15b603d19d2dcf7ccfea24c1d5bf083f71c16e` in CI run [49104348073](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49104348073); test job reported 522 passed and Ruff passed. Merged as commit `51c2873cf156f6449b2e4ff4f6a502fa3f06195d`.
- [ ] Tenant branding, scheduled delivery and statutory/tax compliance remain separate milestones.


### Cash Flow Statement CSV Export v1 (merged PR #69, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/cash-flow-statement.csv` using the existing direct-method calculation and `billing:read` authorization.
- [x] Export cash-equivalent account metadata and one summary row per currency, including opening/closing cash, operating/investing/financing flows, signed and gross unclassified movement, reconciliation and classification completeness.
- [x] Preserve currency separation, escape spreadsheet-formula-leading untrusted account text and return safe no-store CSV headers.
- [x] Enforce a 500-account hard cap with HTTP 422 rather than silently truncating; retain the JSON endpoint for full reports.
- [x] Add API tests and update `docs/CASH_FLOW_STATEMENT_API_V1.md` and `docs/ACCOUNTING_REPORTS_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `74ac15b7345a9b6b7a295976eeba43057bcec370` in CI run [49104617361](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49104617361); test job reported 525 passed and Ruff passed. Merged as commit `308ce0badd4059fbfa6ced1b4b095c2d3e82940c`.
- [ ] PDF/XLSX exports, scheduled delivery, tenant branding and statutory/tax compliance remain separate milestones.


### Income Statement CSV Export v1 (merged PR #71, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/income-statement.csv` using the existing posted/reversed journal calculation and `billing:read` authorization.
- [x] Export revenue and expense account details plus per-currency revenue, expense and net-income summary rows.
- [x] Preserve currency separation, escape spreadsheet-formula-leading untrusted account text and return safe no-store CSV headers.
- [x] Enforce a 500-account hard cap with HTTP 422 rather than silently truncating; retain the JSON endpoint for complete larger reports.
- [x] Add API tests and update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `e8732d1321a49b5ee299ee33f11bb95f12cb6443` in CI run [49104884101](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49104884101); test job reported 528 passed and Ruff passed. Merged as commit `552f5e85bd73dfa0e74f0b143294d72eb67f1b8a`.
- [ ] PDF/XLSX exports, scheduled delivery, tenant branding and statutory/tax compliance remain separate milestones.


### Trial Balance CSV Export v1 (merged PR #73, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/trial-balance.csv` using the existing tenant-local as-of calculation and `billing:read` authorization.
- [x] Export every account, including zero-activity accounts, with account type, active status, debit/credit totals and normal-balance amount.
- [x] Add one summary row per currency with debit total, credit total and difference; preserve currency separation and do not perform FX conversion.
- [x] Escape spreadsheet-formula-leading untrusted account text, return safe no-store CSV headers and enforce a 500-account hard cap with HTTP 422 rather than silently truncating.
- [x] Add API tests and update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `85e5af4755384f7d60cc3cdc96d581854b48a670` in CI run [49105147856](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49105147856); test job reported 531 passed and Ruff passed. Merged as commit `127783b027ec2c4d95906113602238581c1a9d87`.
- [ ] PDF/XLSX exports, scheduled delivery, tenant branding and statutory/tax compliance remain separate milestones.


### General Ledger CSV Export v1 (merged PR #75, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.csv` using the existing general-ledger calculation and `billing:read` authorization.
- [x] Export a report summary row and all transaction rows with journal references/descriptions, effective timestamps, line side/amount, memo and running balance.
- [x] Include opening/closing balances and total line count; preserve tenant-local inclusive date boundaries and normal-side balance semantics.
- [x] Escape spreadsheet-formula-leading untrusted text, use a UUID-based safe filename and return no-store/nosniff CSV headers.
- [x] Enforce a 500-journal-line hard cap with HTTP 422 rather than silently truncating; retain paginated JSON for larger ledgers.
- [x] Add API tests and update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- [x] All three required CI jobs passed on exact PR head `c3cdfe53b794edd235a8daf782e574155724c5a3` in CI run [49105630407](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49105630407); test job reported 534 passed and Ruff passed. Merged as commit `b1bf0dc231e81eab38d95fcc4dcbd185162abc13`.
- [ ] PDF/XLSX exports, scheduled delivery, tenant branding and statutory/tax compliance remain separate milestones.


### Balance Sheet and Income Statement PDF Export v1 (merged PR #77, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/balance-sheet.pdf` and `GET /operator/reports/accounting/income-statement.pdf` using authenticated `billing:read` authorization.
- [x] Render deterministic A4 landscape PDFs with account-level detail and per-currency financial summaries.
- [x] Preserve tenant-local as-of/inclusive date semantics and posted/reversed journal history; do not combine currencies or perform FX conversion.
- [x] Enforce a 500-account hard cap with HTTP 422 rather than silently truncating; keep JSON report endpoints available for larger reports.
- [x] Return safe PDF attachment headers with no-store and nosniff protections; exports are read-only.
- [x] Update accounting report API contracts and add renderer/API tests.
- [x] All three required CI jobs passed on exact PR head `273f6bf431aca8653d30bea4d25fe1a1c6bd4e09` in CI run [49786411787](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49786411787). Merged as commit `2e1b779a453d04f7518d27a65dcf321f9c47c612`.
- [ ] XLSX exports, scheduled delivery, tenant branding and statutory/tax compliance remain separate milestones.


### Trial Balance PDF Export v1 (merged PR #79, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/trial-balance.pdf` using authenticated `billing:read` authorization.
- [x] Render A4 landscape PDF with account type, active status, debit/credit totals and normal-balance amounts, including zero-activity accounts.
- [x] Include separate debit, credit and difference summaries per currency; no FX conversion or cross-currency aggregation.
- [x] Preserve existing tenant-local as-of report calculation and enforce a 500-account hard cap with HTTP 422; JSON remains available for larger reports.
- [x] Add safe attachment headers, renderer/API/tenant-scope/cap tests and update API contract documentation.
- [x] All required CI jobs passed on exact PR head `009bc3f91d8cc7fe84393457118ba3da88beb7d2` in run [49787064598](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49787064598). Merged as commit `7706e34642233d41effc4c380bb752ccee2239df`.
- [ ] XLSX exports, scheduled delivery, tenant branding and statutory/tax compliance remain separate milestones.


### Cash Flow Statement PDF Export v1 (merged PR #81, CI green)
- [x] Add deterministic A4 landscape PDF rendering for the direct-method cash flow statement.
- [x] Add tenant-scoped `GET /operator/reports/accounting/cash-flow-statement.pdf` with authenticated `billing:read` authorization.
- [x] Include opening/closing cash, operating/investing/financing activity, unclassified movements, net change and ledger reconciliation details separately by currency.
- [x] Include configured effective-dated cash-equivalent accounts and explicitly document posted/reversed journal basis; no FX conversion or cross-currency aggregation.
- [x] Enforce a 500-cash-account hard cap with HTTP 422 rather than silent truncation; use safe PDF attachment headers and no-store/nosniff protections.
- [x] Renderer/API tests and `docs/ACCOUNTING_REPORTS_API_V1.md` updated. All three required CI jobs passed on exact PR head `1034b26ea2637f96d600c1cb318a3f7f3342f92a` in CI run [49791733667](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49791733667).
- The export is a read-only management report and does not claim statutory/tax compliance.


### General Ledger PDF Export v1 (merged PR #83, CI green)
- [x] Add deterministic A4 landscape PDF rendering for a single account's general ledger.
- [x] Add tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.pdf` with authenticated `billing:read` authorization.
- [x] Include account code/name/type/currency, tenant timezone, opening/closing normal-side balances, journal activity and running balances.
- [x] Preserve posted/reversed journal basis and tenant-local inclusive date range; no currency conversion or cross-currency aggregation.
- [x] Enforce a 500-journal-line hard cap with HTTP 422 rather than silent truncation; use safe PDF attachment headers.
- [x] Add renderer/API tests for tenant scope, safe headers, missing account, invalid date range, empty activity and the export cap. Update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `a88a9380e0456d5e1e9aecc5544f363e31c7059a` in run [49803382956](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49803382956).
- The export is a read-only management report, not a statutory/tax compliance claim.


### Trial Balance XLSX Export v1 (merged PR #85, CI green)
- [x] Add OpenPyXL as a runtime dependency for native Excel workbook generation.
- [x] Add tenant-scoped `GET /operator/reports/accounting/trial-balance.xlsx` with authenticated `billing:read` authorization.
- [x] Produce Report Info, Accounts and Currency Totals worksheets, with frozen headers, filters, readable column widths and numeric monetary cells.
- [x] Preserve currency separation and escape formula-leading untrusted text as literal cell values.
- [x] Enforce a 500-account hard cap with HTTP 422 rather than silent truncation; use safe XLSX attachment/no-store/nosniff headers.
- [x] Add workbook/API tests and update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `59a7e9f3fdbfc32601d8330ba3995c4d5c39da9c` in run [49804582259](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49804582259).
- The export is a read-only management report, not a statutory/tax compliance claim.


### General Ledger XLSX Export v1 (merged PR #87, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.xlsx` with authenticated `billing:read` authorization.
- [x] Produce Report Info, Summary and Transactions worksheets with account metadata, date range, timezone, opening/closing balances, total lines and journal activity with running balances.
- [x] Use numeric monetary cells with four-decimal display precision and store formula-leading untrusted text as literal strings.
- [x] Enforce a 500-journal-line hard cap with HTTP 422 rather than silent truncation; return safe XLSX attachment/no-store/nosniff headers.
- [x] Add renderer/API tests for tenant scope, safe headers, missing account, invalid range, empty activity and export cap; update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `6fcaecaf78cf96732be507c1d9b684e1ffcb0cfe` in run [49805506127](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49805506127).
- Read-only management report; no FX conversion, cross-currency aggregation or statutory/tax compliance claim.


### Accounts Receivable Aging XLSX Export v1 (merged PR #89, CI green)
- [x] Add tenant-scoped `GET /operator/reports/accounting/accounts-receivable-aging.xlsx` with authenticated `billing:read` authorization.
- [x] Produce Report Info, Invoices and Currency Aging worksheets from the existing historical as-of aging calculation.
- [x] Include invoice/customer snapshots, dates, invoice/debit/credit/allocation/reversal amounts, outstanding amount, days overdue and aging bucket.
- [x] Include invoice counts, outstanding balances and current/1-30/31-60/61-90/91+ day totals separately per currency.
- [x] Use numeric monetary cells with four-decimal display precision, formula-injection-safe literal text and safe attachment/no-store/nosniff headers.
- [x] Enforce a 500-outstanding-invoice hard cap with HTTP 422; add renderer/API tests and update AR Aging and Accounting Reports API contracts.
- All three required CI jobs passed on exact PR head `7a0fb40d0413951bc4af0b35ada593ee2c724a04` in run [49806132060](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49806132060).
- Read-only management report; no FX conversion or statutory/fiscal compliance claim.


### General Ledger PDF Export v1 (merged PR #83, CI green)
- [x] Add deterministic A4 landscape PDF rendering for one tenant-owned account ledger, including account identity/type/currency, tenant timezone, opening and closing normal-side balances, journal activity and running balances.
- [x] Add tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.pdf` with authenticated `billing:read` authorization.
- [x] Enforce a 500-journal-line hard cap with HTTP 422 rather than silent truncation; use safe attachment, no-store and nosniff response headers.
- [x] Cover renderer/API behavior, tenant scope, missing accounts, invalid ranges, empty activity and export limits in tests. Update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- [x] All three required CI jobs passed on merged PR head `a88a9380e0456d5e1e9aecc5544f363e31c7059a`: test suite, FreeRADIUS REST integration and Ubuntu 24.04 RADIUS package validation.
- Merged as commit `90f06e54f317b807e3b6382b0a0366f3b0872482`. This is a read-only management report with no FX conversion, cross-currency aggregation or statutory/tax compliance claim.


### Financial Statement XLSX Exports v1 (merged PR #93, CI green)
- [x] Add tenant-scoped Balance Sheet, Income Statement and Cash Flow Statement XLSX endpoints, protected by authenticated `billing:read` authorization.
- [x] Reuse existing report calculations and produce Report Info, Accounts/Cash Accounts and Currency Totals worksheets as applicable.
- [x] Store monetary amounts as numeric Excel cells with four-decimal display precision; keep totals separated by currency and protect untrusted text against formula injection.
- [x] Enforce a 500-account/cash-account hard cap with HTTP 422 rather than silent truncation; use safe XLSX attachment, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff` headers.
- [x] Add renderer/API tests and update `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `9b8134851dabeb052fc47bd78821478984b091dc` in run [49869434900](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49869434900). Merged as commit `3dfec2537115063fa6a1d372830034f9b9ac2774`.
- No FX conversion, cross-currency aggregation or statutory/tax compliance claim.


### Scheduled Accounting Report Delivery v1 (merged PR #95, CI green)
- [x] Add tenant-scoped recurring schedules for Balance Sheet, Income Statement and Cash Flow Statement XLSX reports.
- [x] Support daily, weekly and monthly local-time scheduling with IANA timezone handling and previous completed calendar periods.
- [x] Add a separate durable delivery queue with tenant-consistent foreign keys, unique occurrences, fenced leases, bounded retries, dead-letter state, delivery audit and tenant-scoped history.
- [x] Recheck active tenant membership and `billing:read` role eligibility before report generation; accept operator user IDs only, never arbitrary email addresses.
- [x] Add SMTP STARTTLS delivery, systemd deployment, Prometheus metrics/alerts, API contract and tests.
- All three required CI jobs passed on exact PR head `0103a2f8ee03d2d5e3b8a1b993933f96ca8b50aa` in run [50030982875](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/50030982875). Test suite: 595 passed; Ruff lint passed.
- Merged as commit `ac2a420f79a1168764c07c6d97a221e0c24ea62b`.
- SMTP delivery is at-least-once, not exactly-once. v1 is XLSX-only for the three financial statement reports; no arbitrary external recipients, FX conversion or statutory/tax compliance claim.


### Payment Gateway Adapter Conformance v1 (merged PR #97, CI green)
- [x] Harden canonical verified gateway event validation for bounded, trimmed identifiers, canonical statuses, finite positive Decimal amounts, uppercase currency, timezone-aware timestamps and SHA-256 payload digests.
- [x] Expand adapter contract tests for malformed values, oversized identifiers, registry binding and invalid verifier implementations.
- [x] Document exact-raw-body signature verification, authenticated timestamps, bounded replay windows, duplicate-key rejection, secret handling, required test vectors and provider release evidence.
- [x] All three required CI jobs passed on exact PR head `bac16e4c9ee6a474e265f3e701c9632a140b7529` in CI run [50052309772](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/50052309772).
- Merged as commit `82d36d5800d563a6d9aee937dda1351a148b8912`.
- Provider-neutral only: no SSLCommerz, bKash, Nagad, Stripe or other concrete gateway is certified. Tenant-scoped encrypted merchant-account routing is implemented in merged PR #99; concrete provider adapters, official signing tests and sandbox evidence remain separate release gates.


### Tenant-Scoped Payment Gateway Credentials v1 (merged PR #99, CI green)
- [x] Add tenant-owned provider/account aliases with global uniqueness and immutable tenant binding.
- [x] Store flat provider credential bundles using AES-256-GCM envelope encryption and a dedicated AWS KMS encryption context. Store only ciphertext, nonce, wrapped data key and KMS key-version metadata.
- [x] Add append-only credential versions, optimistic concurrency for rotation, atomic active-version switching, disable controls and reactivation only through a new version.
- [x] Add operator credential create/rotate, metadata-list and disable APIs protected by `billing:gateway:manage`, CSRF/origin validation and immutable audit events. API responses and audit metadata never contain credential values.
- [x] Route webhooks by `(provider, account_key)`; resolve tenant and active credential server-side, use server-registered verifier factories, and rate-limit by source/account.
- [x] Bind payment intents, provider order references, event IDs and transaction IDs to the exact merchant account. The webhook body cannot choose tenant or credentials.
- [x] All three required CI jobs passed on exact PR head `edb7b5e230f0c9604f6e20054ee4eae7268b84af` in run [50058285461](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/50058285461). Unit/PostgreSQL integration tests and Ruff passed.
- Merged as commit `0b9c0680411986c7eb2aa8ef4b5f20ca50092b52`; migration `0043_payment_gateway_credentials_v1.sql`.
- Configure `PAYMENT_GATEWAY_KMS_KEY_ID`, AWS KMS permissions and the `aws-kms` optional dependency before enabling credential management. No concrete provider factory is registered or certified; provider-specific official signing/replay tests and sandbox interoperability evidence remain mandatory.


### Multi-provider payment gateway rollout v1 (design recorded)
- [x] Confirm the initial provider scope: SSLCommerz, bKash Tokenized Checkout, Nagad Online Payment and Stripe.
- [x] Record the provider-specific lifecycle differences and security gates in `docs/MULTI_PROVIDER_PAYMENT_GATEWAY_ROLLOUT_V1.md`.
- [x] Decide that checkout creation, notification authentication and server-side settlement reconciliation are separate adapter capabilities; the existing verified-event processor remains the only ledger boundary.
- [x] Add provider-neutral checkout, bounded notification and settlement-reconciliation lifecycle contracts with exact intent matching (merged PR #102; CI green).
- [ ] Complete SSLCommerz rollout and certify end to end. Strict v4 client and dedicated validated IPN are merged. The active hosted-checkout branch adds authenticated operator checkout creation from server-owned intents, tenant-bound active credentials, platform-owned HTTPS callbacks, durable one-session-per-intent idempotency, PII-minimized contact handling and a default-off live-mode gate. Remaining: persistent/verified subscriber contact fields, full PostgreSQL end-to-end provider fixtures, official sandbox certification, reconciliation runbook and live enablement approval.
- [ ] Implement Stripe checkout creation, exact raw-body webhook signature verification and server-side payment-object reconciliation.
- [ ] Implement bKash against a pinned officially onboarded Tokenized Checkout API version, including token lifecycle, execute/query and timeout reconciliation.
- [ ] Obtain Nagad's current official merchant integration guide and sandbox access before implementing its cryptography or callback protocol.
- [ ] Complete provider-specific automated vectors, tenant/account isolation, credential rotation, sandbox interoperability and operational reconciliation evidence before enabling any provider for production.
- Scope exclusions for the first checkout release: external refunds, payouts, recurring charges and saved payment methods remain separate milestones.


### Controlled payment gateway risk release (implementation branch)
- [x] Add one-time release metadata and a database guard that only links a cleared review to a matching gateway payment.
- [x] Route release through the existing verified-payment processor, not a parallel ledger-writing path.
- [x] Reject ordinary webhook confirmation whenever a risk-review record exists for the payment intent.
- [x] Require tenant-scoped permission, recent MFA, Origin and CSRF checks; write release/replay audit events.
- [x] Keep the release event deterministic and idempotent, built only from immutable server-side evidence.
- [ ] Run migration, PostgreSQL integration, full unit/Ruff, FreeRADIUS REST integration and Ubuntu 24.04 package CI on the final PR head.
- [ ] Implement SSLCommerz-specific IPN validation and durable risk-review creation, then certify with official sandbox evidence before enabling the provider.


### SSLCommerz validated IPN intake (implementation branch)
- [x] Add dedicated form-IPN endpoint, bounded parser, rate limits and active merchant-account/KMS credential resolution.
- [x] Call the server-side Order Validation API and reconcile validation ID and order identity with the IPN.
- [x] Route risk level 1 to durable immutable review evidence without posting payment or subscriber credit.
- [x] Route risk level 0 through the existing verified-payment processor.
- [x] Normalize provider-local timestamps to UTC using the documented Bangladesh timezone policy and digest normalized evidence.
- [x] Add hosted checkout route, operator-supplied contact contract and platform-owned callback URL configuration (active PR #109).
- [ ] Add full PostgreSQL end-to-end tests and certify against official SSLCommerz sandbox before live enablement.


### SSLCommerz hosted checkout (implementation branch)
- [x] Add authenticated operator checkout endpoint bound to a pending tenant-owned payment intent.
- [x] Source amount, currency, order reference, subscriber display name and merchant account from server-side records.
- [x] Build success/fail/cancel/IPN callbacks only from the platform HTTPS base URL.
- [x] Persist one checkout session per intent with a short creation lease and immutable session identity.
- [x] Return the same hosted URL on safe retries; mark ambiguous provider outcomes as unknown and never blindly retry.
- [x] Require both verified subscriber profile channels; reject contact overrides and persist only a SHA-256 digest plus contact version.
- [x] Keep SSLCommerz live credentials disabled by default unless the explicit live enablement flag is set.
- [x] Add persistent encrypted subscriber email/phone profiles and a one-time verified customer-contact workflow.
- [ ] Add full PostgreSQL end-to-end tests and complete official sandbox certification before live enablement.

### Subscriber contact privacy and SSLCommerz verification

- [x] Tenant-scoped subscriber contact profile storage with KMS envelope encryption, masked operator reads, RBAC and audit metadata.
- [x] Durable email/SMS verification challenge delivery, bounded attempts, expiry, one-time consumption and immutable challenge evidence.
- [x] Bind SSLCommerz checkout to verified subscriber profile contacts; reject missing or unverified channels.
- [x] End-to-end PostgreSQL tests for challenge replay, expiry, wrong-channel attempts, contact-change invalidation and checkout gating.

### Subscriber contact verification implementation

- [x] Durable one-time challenge storage bound to tenant, subscriber, channel and contact version.
- [x] KMS-encrypted delivery code and HMAC-peppered challenge digest.
- [x] Ten-minute expiry, five attempts, three challenges/hour, one-time consumption and contact-change invalidation.
- [x] SMTP email worker and configurable HTTPS JSON SMS delivery adapter.
- [ ] Configure and test the production Bangladesh SMS provider contract.
- [x] Change SSLCommerz checkout to require verified profile email and phone, with end-to-end checkout gating tests.

### SSLCommerz verified-contact checkout gate

- [x] Checkout request no longer accepts operator-supplied customer email/phone.
- [x] Require both verified subscriber contact channels and decrypt them only server-side.
- [x] Bind each checkout session to the exact verified contact version and server-derived contact digest.
- [x] Invalidate in-progress checkout sessions when the subscriber contact version changes.
- [x] Complete PostgreSQL IPN validation, risk-review, controlled-release and duplicate-settlement lifecycle tests.
- [ ] Complete official SSLCommerz sandbox certification and production reconciliation signoff.


### SSLCommerz certification

- [x] Add sandbox certification matrix, evidence template and reconciliation runbook.
- [ ] Run official SSLCommerz sandbox certification with an authorized merchant account.
- [ ] Obtain provider approval and explicit production signoff before enabling live mode.


### Payment Gateway Reconciliation Operations v1 (design recorded)
- [x] Define provider-neutral recovery triggers for lost callbacks, pending/unknown outcomes, checkout uncertainty and operator-requested reconciliation.
- [x] Specify durable PostgreSQL queue states, fenced worker leases, bounded retry/dead-letter policy and append-only attempt evidence.
- [x] Require provider-side authoritative query methods and exact intent/account/environment matching before a canonical verified event can be emitted.
- [x] Preserve the existing verified-payment processor as the only ledger boundary; no reconciler may write payments or journals directly.
- [x] Define tenant-scoped operator controls, MFA-gated dead-letter replay, risk-review protections, metrics and failure-test acceptance criteria in `docs/PAYMENT_GATEWAY_RECONCILIATION_OPERATIONS_V1.md`.
- [x] Add migration 0052 with tenant-bound reconciliation jobs, fenced lease generations, retry states and append-only attempt history.
- [x] Add PostgreSQL repository operations for idempotent enqueue, SKIP LOCKED leasing, fenced completion and expired-lease recovery.
- [x] Add authenticated operator reconciliation request endpoint and append-only audit event.
- [x] Add an injectable worker framework that refuses to lease jobs until a server-owned provider adapter is registered.
- [x] Add repository and worker unit tests for idempotency, tenant/intent binding, lease fencing, retry bounds and disabled-adapter behavior.
- [x] Pass all three required CI jobs on exact implementation PR head `7576abca70578e1b094146534a7e3e629ff74e3f` in run [50639329944](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/50639329944): 727 tests passed, Ruff passed, FreeRADIUS REST integration passed and Ubuntu 24.04 package compatibility passed.
- [x] Implement the SSLCommerz, Stripe and bKash authoritative query adapters and register them through explicit server-owned provider flags.
- [ ] Complete provider sandbox lost-callback/timeout recovery scenarios, production metrics/alert thresholds and explicit security/finance/operations approval. Live processing remains disabled.
- [ ] Add provider query implementations only against pinned official API profiles and authorized sandbox evidence. Nagad remains blocked until its current official merchant guide and sandbox access are provided.
- [ ] Complete provider-by-provider sandbox recovery scenarios and explicit production approval. All live-mode gates remain closed.


### SSLCommerz transaction-query reconciliation adapter (implementation branch)

- [x] Add the official Transaction Query API client using the merchant transaction ID from the server-owned payment intent.
- [x] Validate provider API authentication status, result count, exact transaction reference and documented transaction states.
- [x] Revalidate every successful query result through the existing Order Validation API before canonical event creation.
- [x] Resolve active encrypted merchant credentials by exact tenant/provider/account/version and decrypt through the payment KMS context.
- [x] Route risk level 1 to immutable risk-review evidence; never auto-post or bypass dual control.
- [x] Route risk level 0 through the existing verified gateway event processor only.
- [x] Add unit tests for query parsing, malformed/ambiguous provider records, pending state, canonical processor handoff and risk hold.
- [x] Add PostgreSQL integration/concurrency tests for duplicate enqueue, tenant/intent binding, concurrent `SKIP LOCKED` leasing, provider-scoped expired-lease recovery and lease-generation fencing across SSLCommerz, Stripe and bKash.
- [x] Cover SSLCommerz risk-review idempotency, canonical payment posting and duplicate provider events in PostgreSQL.
- [ ] Add provider-certified Stripe and bKash end-to-end sandbox recovery evidence.
- [x] Wire SSLCommerz, Stripe and bKash adapters into the immutable server-owned registry with provider-filtered leasing and expired-lease recovery.
- [ ] Run official SSLCommerz sandbox timeout/lost-IPN recovery scenarios and record redacted provider-side evidence.
- [ ] Keep `SSLCOMMERZ_LIVE_ENABLED=false` until certification and explicit production approval.
- See `docs/SSLCOMMERZ_RECONCILIATION_V1.md`.


### Frontend reconciliation match history
- [x] Reuse the existing tenant-scoped append-only match-event API for operator review.
- [x] Add typed frontend models and bounded latest-100 event retrieval.
- [x] Show match, unmatch and automatic-match activity with actor, source and reason in the read-only reconciliation workspace.
- [x] Add frontend contract tests and document the audit boundary.
- [ ] Pass frontend lint, typecheck, tests and the full required GitHub Actions matrix on the final PR head.


### Operator refund ledger workspace
- [x] Add typed client access to the existing tenant-scoped posted refund history endpoint.
- [x] Add a read-only payment selector and immutable refund history view with authoritative refunded balance.
- [x] Keep approval requests separate from posted refund records and expose no financial mutation controls.
- [x] Add frontend contract tests and workspace documentation.
- [ ] Pass frontend lint, typecheck, tests and the full required GitHub Actions matrix on the final PR head.


### Operator general ledger workspace
- [x] Add typed client models for trial balance accounts, account ledger activity and immutable journal detail.
- [x] Add account search, inclusive date filters, server-calculated opening/running/closing balances and paginated journal activity.
- [x] Add bounded PDF, CSV and XLSX export actions using existing backend endpoints.
- [x] Add authenticated journal detail route with immutable debit/credit lines and reversal metadata.
- [x] Add frontend contract tests and workspace documentation.
- [ ] Pass frontend lint, typecheck, tests and the full required GitHub Actions matrix on the final PR head.

### MS-CHAPv2 isolated lab evidence collection
- [x] Add a repeatable evidence template covering lab isolation, package/source versions, synthetic tenant mapping, helper process visibility, protocol correctness, fail-closed behavior, performance budgets, production boundary checks and teardown.
- [ ] Execute the template only after the user confirms access to three disposable isolated VMs and the lab owner authorizes provisioning.
- [ ] Complete runtime Samba helper interoperability and tenant-isolation gates before considering any production adapter design.
- [ ] Keep PAP/Argon2id as the only production-enabled subscriber authentication method until separate production approval.
- See docs/MSCHAPV2_LAB_EVIDENCE_TEMPLATE.md.
