# Project State

Last updated: 2027-01-01
- bKash Tokenized Checkout is merged in PR #130 with migrations 0054 (checkout sessions) and 0055 (encrypted token cache). The flow treats browser returns as untrusted signals and requires server-side Execute/Query reconciliation before canonical payment processing. Official merchant sandbox certification and production approval remain outstanding; BKASH_LIVE_ENABLED remains false.
- Stripe Checkout and signed webhook integration is merged in PR #129 with migration 0053 (after reconciliation migration 0052). It validates raw-body signatures, merchant account, provider object, tenant/intent/order/amount/currency and canonical event idempotency. Stripe live mode remains disabled; direct Stripe onboarding is not available to Bangladesh-registered businesses, so only an eligible authorized merchant may certify test mode.

- SSLCommerz production-boundary hardening is ported onto the current mainline in PR #128: checkout redirects are pinned to the credential environment and standard HTTPS port; IPN bodies are streamed with a 32 KiB cap and checkout JSON with a 1 KiB cap. Live mode remains disabled and official sandbox certification remains external.


## Repository
- Project: ISP RADIUS Enterprise V2
- Repository: https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global
- Active development is on feature branches with pull requests targeting main. V1 is out of scope; do not modify V1.

## Completed backend capabilities
- Tenant-scoped RADIUS authentication, accounting event ingestion, idempotent session projection and usage metering.
- Controlled pre-settlement invoice voiding with exact linked journal reversal, MFA-gated operator API, immutable void history and tenant-scoped idempotency (migration 0041, PR #51).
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
- PR #150 records the MS-CHAPv2 helper-transport security gate: Samba `ntlm-server-1` stdio is the preferred candidate to investigate; command-line challenge/response exposure is not approved. Runtime work remains blocked pending package-matched isolated Ubuntu 24.04/Samba AD lab evidence. PAP/Argon2id remains the only production-enabled subscriber authentication method.
- FreeRADIUS 3.2 deployment installer merged in PR #12. It defaults to prepare-only, supports an explicit Ubuntu 24.04 amd64 REST-module install, and leaves active virtual-server/NAS client changes operator-reviewed.
- Network adapter contract v1 merged in PR #13: typed adapter errors, server-derived request context, bounded read-only session inventory, and explicit capability enforcement.
- MikroTik RouterOS read-only PPP active-session inventory adapter merged in PR #14 (`dd545727948ca9507086e95ec8316613a08a9963`). It uses HTTPS GET only, trusted TLS, tenant-scoped username mapping, bounded response/snapshot pagination, and no device mutation. Mock/unit/PostgreSQL/Ruff, Ubuntu 24.04 package validation, and FreeRADIUS REST/PAP CI jobs passed in run [47179537988](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/47179537988). Live RouterOS CHR/hardware interoperability remains pending; no live-device compatibility is claimed.
- Juniper MX read-only subscriber inventory adapter merged in PR #16 (`c2bfd677aa19f17332904a4341b2c408f290f32f`). It uses a fixed NETCONF `get-subscribers` RPC, mandatory SSH host-key verification, tenant-scoped identity mapping and bounded XML/snapshot pagination. CI passed all three jobs in run [47300251971](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/47300251971). Live model/Junos release and least-privilege NETCONF validation remain pending.
- Huawei BNG/OLT architecture proposal merged in PR #17 (`afb0728af91bf77e590cd06ab46b9a3a64ddbb70`). It keeps BNG sessions and OLT inventory separate, requires exact model/release profiles, and prohibits unverified RPC/YANG/MIB/CLI assumptions. All three CI jobs passed in run [47300665904](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/47300665904).
- Double-entry ledger integrity hardening merged in PR #22 (`c4e94a267edfe69300de11b42d3e9c6360b7ffa8`): account-currency composite foreign keys, serialized line mutations, immutable posted/reversed headers, and exact linked reversal validation. CI run #550 passed all three required jobs.
- OLT device-inventory contract v1 is implemented on the current feature branch: separate capability-gated ONU, PON-port, optical-metric and alarm reads; bounded opaque-ID queries/pages; timezone-aware observations; finite Decimal optical values with explicit units; and preserved vendor alarm source codes. This is a generic domain contract, not a Huawei driver or hardware compatibility claim. See `docs/ADAPTER_CONTRACT.md`.

- Payment gateway foundation: tenant-scoped encrypted merchant credentials (PR #99), provider-neutral adapter conformance (PR #97), multi-provider rollout design (PR #101), and lifecycle contract (PR #102) are merged. PR #102 adds immutable intent facts, bounded callback inputs, safe checkout URLs and exact order/amount/currency reconciliation checks. No concrete provider is production-enabled or certified.
- SSLCommerz v4 checkout, validated IPN, durable checkout/risk-review lifecycle and controlled risk-release workflows are merged across PRs #103, #108, #109, #110, #113 and #114. Transaction Query API recovery is merged in PR #120; provider-isolated queue/worker foundations are merged in PRs #118–#121. PR #122 adds the guarded SSLCommerz worker CLI, KMS startup validation and private metrics. `SSLCOMMERZ_LIVE_ENABLED` remains false; official sandbox recovery certification and production approval remain outstanding.
- Payment reconciliation foundation is merged in PRs #118–#127: durable tenant-scoped queue, fenced leases, append-only attempts, provider-filtered leasing and expired-lease recovery, immutable server-owned registry, exact-provider dispatch, guarded SSLCommerz worker CLI and private-by-default metrics. Migration-backed PostgreSQL tests cover duplicate enqueue, tenant binding, simultaneous SKIP LOCKED claims, provider-scoped expired-lease recovery, fencing, encrypted SSLCommerz credential decryption, risk-level-1 holds, risk-review idempotency, canonical payment posting, duplicate event handling and worker dispatch isolation. Stripe's server-owned reconciliation adapter is merged in PR #132. The bKash adapter is merged in PR #133 with PostgreSQL-backed reconciliation coverage; its live-mode gate remains closed pending merchant certification. Both are default-off for live processing and require official merchant sandbox evidence before activation. Official SSLCommerz and bKash sandbox certification remains open; all live-mode gates stay disabled. See docs/PAYMENT_RECONCILIATION_WORKER_V1.md and docs/PAYMENT_RECONCILIATION_OPERATIONS_V1.md.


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
- Main includes migrations through 0041. Migration 0037 adds immutable fiscal-period closures and per-account/currency trial-balance snapshots (PR #37). Migration 0038 adds optional per-currency retained-earnings closing profiles and append-only closing journals (PR #39). Migration 0039 adds effective-dated cash-flow account profiles and direct-method reporting (PR #41).
- Apply numbered migrations in order. Back up production databases and test migrations against PostgreSQL 16+ before rollout.
- Schedule bounded cleanup of expired API rate-limit rows.

## Current release gates
- Clean Ubuntu Server 24.04 LTS amd64 host validation and staging NAS PAP/accounting interoperability remain pending.
- MikroTik live CHR/hardware interoperability remains pending.
- Juniper exact XML fixtures, least-privilege NETCONF account and live MX validation remain pending.
- Huawei BNG/OLT exact model, board, VRP release, YANG/MIB package review and live lab validation remain pending.
- Samba AD isolated verifier POC remains gated by clean-host validation and tenant-safe principal handoff.
- Financial workflow design is documented in `docs/BILLING_FINANCIAL_WORKFLOWS.md` (PR #21). Ledger hardening (PR #22), Invoice Engine v1 (PR #23), Payment Intake v1 (PR #24), Payment Allocation/Reversal v1 (PR #26), Refund Recording v1 (PR #27), Credit Note v1 (PR #28), Debit Note v1 (PR #29), receipts v1 (PR #30), bank reconciliation v1 (PR #31), accounting reports v1 (PR #34), accounting configuration v1 (PR #35), balance sheet report v1 (PR #36) and fiscal-period close v1 (PR #37), optional fiscal-period closing entries v1 (PR #39) cash-flow statement v1 (PR #41), dual-control refund approvals (migration 0040, PR #49) and controlled invoice voiding (migration 0041, PR #51) are merged.
- Frontend implementation and installation wizard remain sequenced after backend API contracts stabilize.
- No adapter mock/CI test is evidence of physical-device compatibility.


## Merged milestone: Invoice Engine v1 (PR #23)
- Merged to `main` in PR #23 (`84d1b04d7aedd1910127e28b50bf45a8e942d241`). Latest CI run #618 passed all three jobs, including 388 tests and Ruff lint. Staging and posting-profile setup remain release gates.
- Migration 0029 adds tenant-scoped invoice drafts/lines, idempotency digests, per-tenant/year numbering, issue-time snapshots, immutable issued documents and tenant/currency posting profiles.
- Runtime service provides Decimal-only calculations, tenant-scoped draft creation/read/list, actor-bound idempotency, issue-time service-plan/customer snapshots and atomic invoice journal posting.
- Operator API routes are mounted under `/operator/invoices`, using the existing operator session, billing RBAC, origin and CSRF controls.
- Invoice issue requires a configured posting profile: active asset receivable account, active revenue account and (when tax is later enabled) active liability tax account. The operator API rejects non-zero tax rates until tenant tax policy is implemented.
- PostgreSQL integration coverage passed for idempotency, issue-time plan changes, balanced ledger posting, tenant isolation and issued-document immutability.
- Payments, allocations, customer credit, refunds, credit notes, receipts, invoice voiding and tax configuration remain out of scope for this first invoice milestone.


## Merged milestone: Payment Intake v1 (PR #24)
- Merged to `main` in PR #24 (`9b98d67f79f364d0fb31a810cf34374434f7cad6`). Latest CI run #653 passed all three jobs, including 392 tests and Ruff lint.
- Migration 0030 adds tenant-scoped manual/gateway payment records, payment intents, immutable provider event receipts, per-tenant/year payment numbering and tenant/currency/channel posting profiles.
- Manual payment intake uses actor-bound idempotency, required received timestamp/reference/reason, Decimal amounts and immutable payment records.
- Provider-neutral gateway verification contract binds provider to a server-owned tenant registry. Provider-specific signature verification is delegated to an adapter; no live gateway provider is claimed as supported.
- Confirmed payments post settlement asset debit and customer-credit liability credit in one transaction. Pending/failed/cancelled events never post money. Duplicate event and external transaction protections are implemented.
- Operator APIs include manual payment, payment-intent, list/detail, tenant-scoped gateway-account credential management and account-bound signed webhooks. Credential management requires `billing:gateway:manage` and AWS KMS configuration. Allocation, refunds, receipts and provider checkout creation remain out of scope.
- Posting profiles must be configured for each tenant/currency/channel before confirmation is enabled. Provider-specific live adapters and staging validation remain pending.


## Merged milestone: Payment Allocation and Reversal v1 (PR #26)
- Merged to `main` in PR #26 (`4f0cf46296701f98dfd068e4aa15ea68ac36fba3`). CI run #702 passed all three required jobs.
- Migration 0031 adds immutable tenant-scoped payment allocations and append-only partial allocation reversals, each linked to a posted journal.
- Allocation and reversal services use idempotency, payment-then-invoice row locking, same-subscriber/currency checks and derived credit/outstanding calculations.
- PostgreSQL triggers independently enforce over-allocation, over-reversal, currency/subscriber consistency and source-journal account mapping.
- Allocation posting debits customer-credit liability and credits accounts receivable. Reversal posting is compensating: debit accounts receivable and credit customer-credit liability.
- Operator APIs expose allocation, reversal, payment credit balance, invoice outstanding balance and allocation history.
- CI covers PostgreSQL allocation/reversal, concurrency, tenant isolation, immutable history, FreeRADIUS REST and Ubuntu 24.04 package validation.

## Merged milestone: Refund Recording v1 (PR #27)
- Merged to `main` in PR #27 (`9ed572e7d58bb2d3da89ca7f1600c092fb024839`). CI run #742 passed all three required jobs, including 404 tests and Ruff.
- Migration 0032 adds immutable tenant-scoped refund records, unique external references and append-only history.
- Refunds consume only payment credit remaining after net invoice allocations and previous refunds. Allocation service and database trigger also prevent refunded credit from being reallocated.
- Refund journals debit the original customer-credit liability and credit the original settlement asset, derived from the immutable source payment journal.
- Operator API records an already-paid refund and lists refund history; it does not initiate an external transfer.
- Dual-control refund approval requests, credit reservations, independent MFA-verified approver decisions and approval-bound refund recording are merged in PR #49 (merge commit f0a0e1e1361571ca878003c02351abe72763df03). Approval is not payout execution. Provider refund APIs, chargebacks, tax and FX remain separate release milestones.

## Merged milestone: Credit Note v1 (PR #28)
- Merged to `main` in PR #28 (`d320ff594569e35a1ce8ff053b5c9c1ebfed3adc`). CI run #767 passed all three required jobs, including 415 tests and Ruff.
- Migration 0033 adds immutable tenant-scoped credit notes and tenant/year numbering.
- Credit notes apply only to outstanding value on issued tax-free invoices. Amounts cannot exceed invoice total less net allocations and previous credit notes.
- Credit note journals debit the original service-revenue account and credit the original receivable account, both derived from the immutable invoice journal.
- Invoice outstanding API and payment-allocation service subtract issued credit notes; a PostgreSQL trigger independently blocks allocations beyond the adjusted receivable.
- Paid/allocated invoices require an explicit allocation reversal before a credit note can be issued. Taxed invoices and excess-credit liability treatment remain out of scope.

## Merged milestone: Debit Note v1 (PR #29)
- Merged to `main` in PR #29 (`a7992566a2b0ba3073aea4dca85a216ef8fa9ac4`). CI run #791 passed all three required jobs, including 425 tests and Ruff.
- Migration 0034 adds immutable tenant-scoped debit notes and tenant/year numbering.
- Debit notes increase receivables on issued tax-free invoices and post a balanced journal using the original invoice receivable and revenue accounts.
- Invoice outstanding and allocation limits include debit notes, credit notes and net payment allocations. Credit-note limits also include previously issued debit notes.

## Merged milestone: Payment and Refund Receipts v1 (PR #30)
- Merged to `main` in PR #30 (`8c5284194e2f3ffc4fd934df0e6ab962d125e99a`). CI run #819 passed all three required jobs, including 429 tests and Ruff.
- Migration 0035 adds immutable tenant-scoped receipt records and tenant/year numbering.
- One receipt can be issued for each confirmed payment and each recorded refund. Repeated/concurrent issue requests return the same receipt.
- Receipt snapshots include subscriber/payer details, source amount/currency/channel/provider/external transaction ID/reference/reason, source event time and posted journal ID.
- Receipt rows are append-only and can be reprinted from the stored snapshot. No payment, refund or journal is created or changed by receipt issuance.
- PDF generation, delivery and tax/fiscal receipt claims remain separate release milestones.

## Merged milestone: Bank Statement Reconciliation v1 (PR #31)
- Merged to `main` in PR #31 (`fc3daa93b33c0c75bba5909e6c669c0f38307750`). CI run #47526801823 passed all three required jobs: PostgreSQL/test suite, FreeRADIUS REST integration and Ubuntu 24.04 package validation.
- Migration 0036 adds immutable tenant-scoped statement batches/lines, active payment/refund matches and append-only match/unmatch events.
- Canonical CSV import is single-currency, bounded to 5 MiB/10,000 rows, and idempotent by tenant/account/file digest. Raw files are not persisted.
- Exact auto-match verifies reference or external transaction ID, amount, currency, direction, posted journal and settlement account. Manual matches require operator reason and still verify amount/currency/direction/account.
- Batch close requires every imported line to be actively matched and verifies line count, totals and date range. Closed batches cannot be changed.
- Bank-specific formats, fees, suspense entries, partial matching, FX, direct bank APIs and full opening/closing balance reconciliation remain out of scope.

## Merged milestone: Accounting Reports v1 (PR #34)
- Merged to `main` in PR #34 (`19ca339dfe2a84da9309529a5c53b6dffdb510c5`). Latest CI run #939 passed all three required jobs; test job reported 446 passed and Ruff passed.
- Read-only tenant-scoped trial balance, general ledger account activity and income statement endpoints use billing:read.
- Reports use tenant-local date boundaries, include posted and reversed journal history, preserve linked reversal effects and keep currencies separate.

## Merged milestone: Accounting Configuration v1 (PR #35)
- Merged to `main` in PR #35 (`c0dd0d9997492a34ae0a2aecd32699672710a83c`). CI run #962 passed all three required jobs; test job reported 463 passed and Ruff passed.
- Tenant-scoped chart-of-accounts list/create and safe metadata update APIs use billing read/write permissions.
- Invoice and payment posting profiles validate account type, currency, active state and tenant ownership; mutations are audited and protected by CSRF/origin controls.
- Account code, type, currency and identity cannot be changed through the API; accounts referenced by posting profiles cannot be deactivated.

## Merged milestone: Balance Sheet Report v1 (PR #36)
- Merged to `main` in PR #36. CI run #972 passed PostgreSQL integration tests, Ruff, FreeRADIUS REST/PAP integration and Ubuntu 24.04 package validation.
- Read-only tenant-scoped as-of balance sheet groups asset, liability and equity accounts by currency.
- Unclosed accumulated earnings are derived from cumulative posted/reversed revenue and expense balances and included in total equity.
- The report preserves the historical effects of original journals and linked reversals, uses tenant-local date boundaries and Decimal/NUMERIC arithmetic, and never aggregates currencies or performs FX conversion.
- The report is a management view. It does not post closing entries or claim statutory/tax compliance.

## Merged milestone: Fiscal Period Close and Trial Balance v1 (PR #37)
- Merged to `main` in PR #37. CI run #977 passed PostgreSQL integration tests, Ruff, FreeRADIUS REST/PAP integration and Ubuntu 24.04 package validation.
- Migration 0037 adds immutable tenant-scoped period closures and per-account/currency period-end trial-balance snapshots.
- Period close uses the tenant IANA timezone, requires completed non-overlapping ranges, blocks draft journals and open overlapping bank statement batches, and permanently blocks new journals in a closed period.
- Tenant row locks serialize close against journal and statement-batch writes. Linked reversals remain possible only in an open period.
- Snapshot and live trial-balance reports preserve account snapshots and validate each currency independently. No reopen, automatic closing journal, retained-earnings roll-forward, cash-flow, tax/VAT, FX or statutory reporting is included.


## Merged milestone: Fiscal Period Closing Entries v1 (PR #39, CI run #997 green)
- Migration 0038 adds tenant/currency retained-earnings profiles validated against active equity accounts in the matching currency.
- Period close can explicitly opt in to balanced revenue/expense closing journals. Existing close behavior remains unchanged by default.
- Closing journals are posted before the immutable period-end snapshot is captured. The closure stores each currency's journal ID, retained-earnings account and signed net income.
- Income-statement reports exclude closing journals and their linked reversals to preserve historical operating results. General ledger and trial balance retain them for audit.
- If any currency has P&L balances but lacks a configured retained-earnings profile, the entire close transaction rolls back without partial journals.
- CI run #997 passed 469 tests (1 warning), Ruff, FreeRADIUS REST/PAP integration and Ubuntu 24.04 package validation.


## Current feature branch: Cash Flow Statement v1
- Branch: `feature/cash-flow-statement-v1`.
- Migration 0039 adds tenant-scoped, effective-dated cash-flow account classifications for cash equivalents, operating, investing and financing activity.
- Cash-equivalent designation is restricted to asset accounts and is permanent. Non-cash account classifications can change prospectively with retained profile history and reason/audit attribution.
- The direct-method report is currency-separated, includes posted/reversed journal history, excludes internal cash transfers and reconciles opening cash plus net movement to ledger closing cash.
- Unclassified cash movement is returned explicitly. A report can reconcile while still indicating incomplete activity classification.
- PostgreSQL integration coverage and CI are pending.


## Merged milestone: Cash Flow Statement v1 (PR #41)
- Merged to `main` on 2026-12-07 as commit `841195e930a9b4419cfad305a5357cd805daefb3`.
- Migration 0039 adds tenant-scoped, effective-dated cash-flow account profiles for cash equivalents, operating, investing and financing activities.
- Cash-equivalent designation is restricted to asset accounts and permanent. Non-cash classifications can be changed prospectively while preserving prior effective intervals, operator attribution and reason.
- The read-only direct-method report uses tenant-local inclusive dates, preserves posted/reversed journal history, separates currencies, excludes internal transfers between cash-equivalent accounts and reconciles opening cash to ledger closing cash.
- Signed and gross unclassified movement are exposed so offsetting unclassified flows cannot incorrectly appear fully classified. CI validation passed: 471 tests, Ruff, FreeRADIUS REST/PAP integration and Ubuntu 24.04 package validation.
- No FX conversion, indirect-method statement, tax/VAT reporting or statutory-compliance claim is included.


## Merged milestone: Accounts Receivable Aging Report v1 (PR #43)
- Merged to `main` on 2026-12-10 as commit `1d0ca6d3dae6077298e3d05a0fcb1a47a0fbf6f3`.
- Read-only tenant-scoped report calculates invoice outstanding balances as of a tenant-local inclusive date from issued invoices, debit notes, credit notes, payment allocations and allocation reversals that existed by the cutoff.
- Provides current, 1-30, 31-60, 61-90 and 91+ day overdue buckets, paginated invoice details and per-currency totals without FX aggregation.
- Operator endpoint requires `billing:read` and derives tenant identity from the authenticated operator session.
- PostgreSQL integration tests, Ruff, FreeRADIUS REST/PAP integration and Ubuntu 24.04 package validation all passed in CI run [48481676255](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48481676255).
- API contract: `docs/AR_AGING_REPORT_API_V1.md`. Historical cutoff and adjustment semantics are covered by integration tests.


## Merged milestone: Ledger Journal Read API v1 (PR #45)
- Merged to `main` on 2026-12-10 as commit `97621995564cd30ee9dbc496c26ab537669f4bcb`.
- Read-only tenant-scoped list and detail APIs expose posted/reversed journal history; drafts are excluded.
- List supports inclusive tenant-local effective dates, status, currency and case-insensitive reference search with bounded pagination.
- Detail returns immutable ordered lines, account metadata and debit/credit totals. Tenant scope comes from the authenticated operator principal.
- PostgreSQL integration, Ruff, FreeRADIUS REST/PAP and Ubuntu 24.04 package validation passed in CI run [48511994571](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48511994571).
- API contract: `docs/LEDGER_JOURNAL_API_V1.md`.


## Merged milestone: Receipt PDF v1 (PR #47)
- Merged to `main` on 2026-12-10 as commit `8b259a2b0117f86625f273bfe248241b2cccab32`.
- Adds deterministic A4 PDF rendering from immutable payment/refund receipt snapshots. The renderer performs no database access and does not mutate financial records.
- Adds authenticated tenant-scoped `GET /operator/receipts/{receipt_id}/pdf` using the existing `billing:read` permission and operator session; cross-tenant receipt IDs return 404.
- PDF responses use `application/pdf`, a receipt-number filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Snapshot text is escaped before rendering. The document is explicitly a receipt record reproduction, not a tax invoice or jurisdiction-specific fiscal receipt.
- ReportLab is a runtime dependency. Renderer/API tests cover payment/refund documents, response headers and tenant isolation.
- All three required CI checks passed on exact PR head `b0ca37014217e6b63145fcf554a8bb11f33a74a4` (CI run [48613984404](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48613984404)).
- Email/SMS delivery, tenant branding, thermal printer layouts and fiscal/tax compliance remain separate milestones.


## Merged milestone: Controlled Invoice Voiding v1 (PR #51)
- Merged to `main` on 2026-12-11 as commit `31a0eb0ad944379311d151b216733594246b2e4c`.
- Migration 0041 adds the terminal `void` state, void metadata and append-only `invoice_void_events`.
- Voiding is limited to issued invoices with no payment-allocation history and no credit/debit notes. Reversed allocations still count as settlement history and block voiding.
- The invoice row lock serializes voiding against allocation and adjustment creation. Database guards require the original invoice journal to be reversed by its exact linked posted reversal.
- The operator endpoint requires `billing:write`, CSRF/origin checks, an idempotency key and MFA verification within 10 minutes.
- Original invoice number, issue snapshots, totals, lines and journal remain preserved. The compensating journal is posted in the same transaction; voiding is not a refund.
- CI run [48834517935](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48834517935) passed PostgreSQL integration tests, Ruff, FreeRADIUS REST/PAP integration and Ubuntu 24.04 package-matched integration.
- API contract: `docs/INVOICE_API_V1.md`.


## Merged milestone: Subscriber Account Statement v1 (PR #53)
- Merged to `main` on 2026-12-11 as commit `c3c3c82fdf91266368750a0170b9a9e977152bd4`.
- Adds a read-only tenant-scoped operator endpoint: `GET /operator/reports/billing/subscribers/{subscriber_id}/account-statement`.
- Statement movements are derived from issued invoices, invoice void events, debit/credit notes, payment allocations and allocation reversals. Refunds and unallocated customer credit are excluded from accounts receivable.
- Opening balance and inclusive period boundaries use the tenant IANA timezone. Debit/credit totals and closing balances remain separated by currency; no FX conversion is performed.
- Running balances are calculated over the complete period before pagination, with stable event ordering so balances remain consistent across pages.
- Voided invoices remain auditable as the original invoice debit plus a separate void credit. The report performs no writes.
- All three required CI checks passed on exact PR head `1c569489d047c25790024efdefd317893832d998` in run [48835492742](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48835492742).
- API contract: `docs/SUBSCRIBER_ACCOUNT_STATEMENT_API_V1.md`.


## Merged milestone: Subscriber Account Statement PDF v1 (PR #55)
- Merged to `main` on 2026-12-12 as commit `aebdf64a8cfe9e07847dfc9e196e6fbf41d5cbdf`.
- Adds a deterministic A4 landscape PDF renderer and tenant-scoped `GET /operator/reports/billing/subscribers/{subscriber_id}/account-statement/pdf` endpoint.
- Reuses the JSON statement service, authenticated tenant context, `billing:read` authorization and tenant-local date boundaries.
- Includes subscriber identity, statement period/timezone, per-currency opening/debit/credit/closing totals and transaction-level running balances.
- Export is read-only, escapes untrusted text, returns safe PDF attachment headers and rejects statements over 500 transactions with HTTP 422 rather than silently truncating.
- All three required CI checks passed on exact PR head `c08ebce8aa597f58bd949454434f5786d909ca32` in run [48842555869](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48842555869).
- API contract: `docs/SUBSCRIBER_ACCOUNT_STATEMENT_API_V1.md`. Email delivery, tenant branding, thermal layouts and statutory/tax compliance remain out of scope.


## Merged milestone: Immutable Invoice PDF v1 (PR #57)
- Merged to `main` on 2026-12-12 as commit `1f871c745ce10841f9fb3973c344ac1e41dcc1e3`.
- Adds deterministic A4 PDF rendering from immutable issued-invoice snapshots and tenant-scoped `GET /operator/invoices/{invoice_id}/pdf` using `invoices:read`.
- Includes invoice identity/status, subscriber snapshot, issue/due dates, service period, ordered line items and monetary totals. Voided invoices remain printable with a clear VOID status and recorded reason; draft invoices are rejected.
- Rendering is read-only, escapes untrusted text and returns safe PDF attachment headers. It is a record reproduction, not a statutory tax/fiscal compliance claim.
- All three required CI jobs passed on exact PR head `7036b087e93563537bab75ff5cd245614d1380bf` in run [48973068954](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48973068954).


## Merged milestone: Credit Note PDF v1 (PR #59)
- Merged to `main` on 2026-12-12 as commit `db515e1a457b1516210ff3b66d171fc733b64f3b`.
- Adds deterministic A4 PDF rendering for immutable issued credit-note records, including note number, issue timestamp, amount/currency, reason and source invoice/subscriber context.
- Adds tenant-scoped `GET /operator/credit-notes/{credit_note_id}/pdf` using `invoices:read`. Both the credit note and source invoice are loaded under the authenticated tenant; cross-tenant IDs return 404.
- Rendering is read-only, escapes untrusted text and returns safe PDF attachment headers. The document reproduces the recorded credit note and does not claim statutory/fiscal compliance.
- Renderer/API tests cover PDF output, response headers and tenant isolation. All three required CI jobs passed on exact PR head `5a2ab24eaadcd07bc620c173bdb0cb64752cd7cb` in run [48993330143](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48993330143).
- API contract: `docs/INVOICE_API_V1.md`.


## Merged milestone: Debit Note PDF v1 (PR #61)
- Merged to `main` on 2026-12-12 as commit `b0569d297f057b006bbad69dd7d6067c48b599ff`.
- Adds deterministic A4 PDF rendering for immutable issued debit-note records, including note number, issue timestamp, amount/currency, reason and source invoice/subscriber context.
- Adds tenant-scoped `GET /operator/debit-notes/{debit_note_id}/pdf` using `invoices:read`. Both debit note and source invoice are loaded under the authenticated tenant; cross-tenant IDs return 404.
- Rendering is read-only, escapes untrusted text and returns safe PDF attachment headers. The document reproduces the recorded debit note and does not claim statutory/fiscal compliance.
- Renderer/API tests cover PDF output, optional source context, response headers and tenant isolation. All three required CI jobs passed on exact PR head `d806c6b6e891bc5b0b12eb3516044430609a7de8` in run [48994263683](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/48994263683).
- API contracts: `docs/DEBIT_NOTE_API_V1.md` and `docs/INVOICE_API_V1.md`.


## Merged milestone: Accounts Receivable Aging CSV Export v1 (PR #63)
- Merged to `main` on 2026-12-12 as commit `4c258c172e1263891114ce47d59f32414deb3912`.
- Adds read-only tenant-scoped `GET /operator/reports/accounting/accounts-receivable-aging.csv`, reusing the historical as-of AR aging calculation and authenticated `billing:read` authorization.
- Exports invoice and subscriber snapshot identifiers, dates, currency, invoice/debit/credit/allocation amounts, outstanding balance, days overdue and aging bucket. Currencies are never combined and no FX conversion is performed.
- Enforces a 500-invoice hard limit with HTTP 422 rather than silently truncating. Spreadsheet-formula-leading untrusted text is escaped; CSV uses safe attachment, no-store and nosniff headers.
- API contract: `docs/AR_AGING_REPORT_API_V1.md`. The export does not modify financial records.
- All three required CI jobs passed on exact PR head `d29689252fe3d80f6359c77ffe878d267dbd6acf` in CI run [49003139647](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49003139647).


## Merged milestone: Accounts Receivable Aging PDF Export v1 (PR #65)
- Merged to `main` as commit `c46126b17dbaf0d19f20abd6ac71550324a38612`.
- Adds deterministic multi-page A4 landscape PDF rendering for the existing historical as-of accounts-receivable aging report.
- Adds read-only tenant-scoped `GET /operator/reports/accounting/accounts-receivable-aging.pdf` using authenticated `billing:read` authorization.
- Includes invoice-level outstanding details and per-currency aging summaries. Currencies are not combined and no FX conversion is performed.
- Enforces a 500-invoice hard cap with HTTP 422 rather than silently truncating; escapes untrusted text and returns safe PDF attachment headers with no-store caching.
- Renderer/API tests and the API contract are maintained in `docs/AR_AGING_REPORT_API_V1.md`.
- All three required CI jobs passed on exact PR head `e04c2b5b99583e716e10d81ee19199775972ad39` in CI run [49004391857](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49004391857).
- This is a management report only. Tenant branding, scheduled delivery and statutory/tax compliance are not included.


## Merged milestone: Balance Sheet CSV Export v1 (PR #67)
- Merged to `main` as commit `51c2873cf156f6449b2e4ff4f6a502fa3f06195d`.
- Adds read-only tenant-scoped `GET /operator/reports/accounting/balance-sheet.csv` using the existing historical as-of balance-sheet service and authenticated `billing:read` authorization.
- Exports asset, liability and equity account details plus per-currency totals for assets, liabilities, posted equity accounts, unclosed accumulated earnings, total equity, total liabilities/equity and balance difference.
- Preserves currency separation, escapes spreadsheet-formula-leading untrusted text and returns safe no-store CSV attachment headers.
- Enforces a 500-account hard cap with HTTP 422 rather than silently truncating; the JSON endpoint remains available for complete larger reports.
- API contract: `docs/BALANCE_SHEET_REPORT_API_V1.md`. Accounting report and AR-aging contract status corrections are included.
- All three required CI jobs passed on exact PR head `fd15b603d19d2dcf7ccfea24c1d5bf083f71c16e` in CI run [49104348073](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49104348073); 522 tests passed and Ruff passed.
- This export is read-only and does not claim statutory/tax compliance.


## Merged milestone: Cash Flow Statement CSV Export v1 (PR #69)
- Merged to `main` as commit `308ce0badd4059fbfa6ced1b4b095c2d3e82940c`.
- Adds read-only tenant-scoped `GET /operator/reports/accounting/cash-flow-statement.csv` using the existing direct-method cash-flow service and authenticated `billing:read` authorization.
- Exports configured cash-equivalent account metadata and per-currency summary rows with opening cash, operating/investing/financing flows, signed and gross unclassified movement, net change, calculated and ledger closing cash, reconciliation difference, reconciliation status and classification completeness.
- Preserves currency separation, escapes spreadsheet-formula-leading untrusted account text and returns safe no-store CSV attachment headers.
- Enforces a 500-cash-account hard cap with HTTP 422 rather than silently truncating; the JSON endpoint remains available for complete larger reports.
- API contract: `docs/CASH_FLOW_STATEMENT_API_V1.md`. Accounting report export coverage is updated in `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `74ac15b7345a9b6b7a295976eeba43057bcec370` in CI run [49104617361](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49104617361); 525 tests passed and Ruff passed.
- The export is read-only and does not claim statutory/tax compliance.


## Merged milestone: Income Statement CSV Export v1 (PR #71)
- Merged to `main` as commit `552f5e85bd73dfa0e74f0b143294d72eb67f1b8a`.
- Adds read-only tenant-scoped `GET /operator/reports/accounting/income-statement.csv` using the existing income-statement service and authenticated `billing:read` authorization.
- Exports revenue/expense account detail and per-currency revenue, expense and net-income summaries from posted/reversed journal history using tenant-local inclusive date boundaries.
- Preserves currency separation, escapes spreadsheet-formula-leading untrusted account text and returns safe no-store CSV attachment headers.
- Enforces a 500-account hard cap with HTTP 422 rather than silently truncating; the JSON endpoint remains available for full larger reports.
- API contract: `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `e8732d1321a49b5ee299ee33f11bb95f12cb6443` in CI run [49104884101](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49104884101); 528 tests passed and Ruff passed.
- This is a management report export and does not claim statutory/tax compliance.


## Merged milestone: Trial Balance CSV Export v1 (PR #73)
- Merged to `main` as commit `127783b027ec2c4d95906113602238581c1a9d87`.
- Adds read-only tenant-scoped `GET /operator/reports/accounting/trial-balance.csv` using the existing tenant-local as-of trial-balance service and authenticated `billing:read` authorization.
- Exports every chart-of-accounts row, including zero-activity accounts, with account type, active status, debit/credit totals and normal-balance amount.
- Adds per-currency summary rows with debit total, credit total and difference. Currencies are not combined and no FX conversion is performed.
- Escapes spreadsheet-formula-leading untrusted account text, returns safe no-store CSV attachment headers and enforces a 500-account hard cap with HTTP 422 rather than silent truncation.
- API contract: `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `85e5af4755384f7d60cc3cdc96d581854b48a670` in CI run [49105147856](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49105147856); 531 tests passed and Ruff passed.
- This is a management report export and does not claim statutory/tax compliance.


## Merged milestone: General Ledger CSV Export v1 (PR #75)
- Merged to `main` as commit `b1bf0dc231e81eab38d95fcc4dcbd185162abc13`.
- Adds read-only tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.csv` using the existing general-ledger service and authenticated `billing:read` authorization.
- Exports a report summary row and every transaction line with journal reference/description, effective timestamp, side/amount, memo and running balance.
- Includes opening/closing balances and total line count; preserves tenant-local inclusive date boundaries and normal-side balance semantics.
- Escapes spreadsheet-formula-leading untrusted text, uses a UUID-based safe attachment filename and returns no-store/nosniff headers.
- Enforces a 500-journal-line hard cap with HTTP 422 rather than silent truncation; the paginated JSON endpoint remains available for larger ledgers.
- API contract: `docs/ACCOUNTING_REPORTS_API_V1.md`.
- All three required CI jobs passed on exact PR head `c3cdfe53b794edd235a8daf782e574155724c5a3` in CI run [49105630407](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49105630407); 534 tests passed and Ruff passed.
- This is a management report export and does not claim statutory/tax compliance.


## Merged milestone: Balance Sheet and Income Statement PDF Export v1 (PR #77)
- Merged to `main` on 2026-12-16 as commit `2e1b779a453d04f7518d27a65dcf321f9c47c612`.
- Adds deterministic A4 landscape PDF exports for the tenant-scoped balance sheet and income statement reports.
- Endpoints: `GET /operator/reports/accounting/balance-sheet.pdf` and `GET /operator/reports/accounting/income-statement.pdf`; both require authenticated `billing:read` authorization and derive tenant scope from the operator session.
- Reuses the established report calculations, preserving tenant-local as-of/inclusive date semantics and posted/reversed journal history.
- Account details and summary totals remain separated by currency. No FX conversion or cross-currency aggregation is performed.
- A 500-account hard cap returns HTTP 422 rather than silently truncating; JSON report endpoints remain available for larger reports.
- PDF responses use safe attachment headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Rendering is read-only and does not mutate financial records.
- API contracts and renderer/API tests were updated in the feature PR.
- All three required CI jobs passed on exact PR head `273f6bf431aca8653d30bea4d25fe1a1c6bd4e09` in CI run [49786411787](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49786411787).
- The exports are management reports and do not claim statutory/tax compliance. XLSX exports, scheduled delivery and tenant branding remain separate milestones.


## Merged milestone: Trial Balance PDF Export v1 (PR #79)
- Merged to `main` on 2026-12-16 as commit `7706e34642233d41effc4c380bb752ccee2239df`.
- Adds tenant-scoped `GET /operator/reports/accounting/trial-balance.pdf` with authenticated `billing:read` authorization and tenant scope derived from the operator session.
- Renders the existing tenant-local as-of trial-balance result as an A4 landscape PDF, including zero-activity accounts, account type, active status, debit/credit totals and normal-balance amounts.
- Provides debit, credit and difference summaries separately for each currency. No FX conversion or cross-currency aggregation is performed.
- A 500-account hard cap returns HTTP 422 rather than silently truncating; JSON remains available for larger reports.
- Uses safe PDF attachment headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Read-only management report, not a statutory/tax compliance claim.
- Renderer, API, tenant-scope, missing-tenant and cap tests added; accounting report API contract updated.
- All required CI jobs passed on exact PR head `009bc3f91d8cc7fe84393457118ba3da88beb7d2` in run [49787064598](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49787064598).


## Merged milestone: Cash Flow Statement PDF Export v1 (PR #81)
- Merged to `main` on 2026-12-16 as commit `f8d86e2264b3a0a017b6acce0b8b47e71f27c785`.
- Tested PR head: `1034b26ea2637f96d600c1cb318a3f7f3342f92a`; all three required CI jobs passed in run [49791733667](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49791733667).
- Adds deterministic A4 landscape PDF output through tenant-scoped `GET /operator/reports/accounting/cash-flow-statement.pdf`, protected by authenticated `billing:read` authorization.
- Reuses the existing direct-method cash-flow report service. The PDF presents opening cash, operating/investing/financing flows, unclassified movement, net change, calculated and ledger closing cash, reconciliation difference/status and classification completeness separately per currency.
- Lists configured effective-dated cash-equivalent accounts and documents posted/reversed journal history. No FX conversion or cross-currency aggregation.
- Enforces a 500-cash-account hard cap with HTTP 422 rather than silently truncating. PDF response uses safe attachment headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Renderer/API tests and `docs/ACCOUNTING_REPORTS_API_V1.md` were updated. This is a read-only management report, not a statutory/tax compliance claim.


## Merged milestone: General Ledger PDF Export v1 (PR #83)
- Merged to `main` on 2026-12-16 as commit `90f06e54f317b807e3b6382b0a0366f3b0872482`.
- Tested PR head: `a88a9380e0456d5e1e9aecc5544f363e31c7059a`; all three required CI jobs passed in run [49803382956](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49803382956).
- Adds tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.pdf`, protected by authenticated `billing:read` authorization.
- A4 landscape output includes account identity/type/currency, tenant timezone, opening/closing normal-side balances, and journal activity with effective timestamp, reference, description, line number, side, amount, memo and running balance.
- Uses the existing general-ledger service and its tenant-local inclusive date range. Posted/reversed journal basis is preserved; currencies are not combined and no FX conversion is performed.
- Enforces a 500-journal-line hard cap with HTTP 422 rather than silent truncation. Uses safe attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Renderer/API tests cover successful rendering, tenant scoping, safe headers, missing account, invalid date range, empty activity and the export cap. `docs/ACCOUNTING_REPORTS_API_V1.md` updated.
- This is a read-only management report, not a statutory/tax compliance claim.


## Merged milestone: Trial Balance XLSX Export v1 (PR #85)
- Merged to `main` on 2026-12-16 as commit `128a90d820317c0d2f60cc872a050fad400af852`.
- Tested PR head: `59a7e9f3fdbfc32601d8330ba3995c4d5c39da9c`; all three required CI jobs passed in run [49804582259](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49804582259).
- Adds tenant-scoped `GET /operator/reports/accounting/trial-balance.xlsx`, protected by authenticated `billing:read` authorization.
- Uses OpenPyXL to create Report Info, Accounts and Currency Totals worksheets. Includes account type/status, currency, debit/credit totals and normal-balance values, including zero-activity accounts.
- Monetary values are numeric Excel cells with four-decimal display precision. Currency totals remain separate and formula-leading untrusted text is stored as literal text.
- Enforces a 500-account hard cap with HTTP 422 rather than silent truncation. Responses use an XLSX attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Workbook/API tests added; `docs/ACCOUNTING_REPORTS_API_V1.md` updated. Read-only management export, not a statutory/tax compliance claim.


## Merged milestone: General Ledger XLSX Export v1 (PR #87)
- Merged to `main` on 2026-12-16 as commit `5121bbe731df37115e290a468cda06963f070d1f`.
- Tested PR head: `6fcaecaf78cf96732be507c1d9b684e1ffcb0cfe`; all three required CI jobs passed in run [49805506127](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49805506127).
- Adds tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.xlsx`, protected by authenticated `billing:read` authorization.
- Workbook contains Report Info, Summary and Transactions worksheets. It includes account identity/type/currency, tenant timezone, inclusive date range, opening/closing balances, total line count, journal references/descriptions, effective timestamps, side, amount, memo and running balance.
- Monetary values are numeric Excel cells with four-decimal display precision. Formula-leading untrusted text is stored as literal text.
- Enforces a 500-journal-line hard cap with HTTP 422 rather than silent truncation. Responses use safe XLSX attachment, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff` headers.
- Renderer/API tests cover tenant scope, safe headers, missing account, invalid range, empty activity and export cap. `docs/ACCOUNTING_REPORTS_API_V1.md` updated.
- Read-only management report; no FX conversion, cross-currency aggregation or statutory/tax compliance claim.


## Merged milestone: Accounts Receivable Aging XLSX Export v1 (PR #89)
- Merged to `main` on 2026-12-16 as commit `4a37c95c16b4705706e4cd9ba6d78fde8cab514c`.
- Tested PR head: `7a0fb40d0413951bc4af0b35ada593ee2c724a04`; all three required CI jobs passed in run [49806132060](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49806132060).
- Adds tenant-scoped `GET /operator/reports/accounting/accounts-receivable-aging.xlsx`, protected by authenticated `billing:read` authorization.
- Workbook contains Report Info, Invoices and Currency Aging worksheets. Invoice detail includes customer/subscriber snapshots, issue/due dates, invoice total, debit notes, credit notes, allocations/reversals, outstanding amount, days overdue and aging bucket.
- Currency Aging includes invoice count, total outstanding and current/1-30/31-60/61-90/91+ day balances separately per currency.
- Monetary values are numeric Excel cells with four-decimal display precision. Formula-leading untrusted text is stored literally.
- Enforces a 500-outstanding-invoice hard cap with HTTP 422 rather than silent truncation. Responses use safe XLSX attachment, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff` headers.
- Renderer/API tests added; `docs/AR_AGING_REPORT_API_V1.md` and `docs/ACCOUNTING_REPORTS_API_V1.md` updated.
- Read-only management report; no FX conversion or statutory/fiscal compliance claim.


## Merged milestone: General Ledger PDF Export v1 (PR #83)
- Merged to `main` as commit `90f06e54f317b807e3b6382b0a0366f3b0872482`.
- Tested PR head: `a88a9380e0456d5e1e9aecc5544f363e31c7059a`; all three required CI jobs passed: main test suite, FreeRADIUS REST integration and Ubuntu 24.04 RADIUS package validation.
- Adds deterministic A4 landscape PDF output through tenant-scoped `GET /operator/reports/accounting/accounts/{account_id}/ledger.pdf`, protected by authenticated `billing:read` authorization.
- Uses the existing general-ledger calculation and presents account identity/type/currency, tenant timezone, opening/closing normal-side balances, journal effective timestamps, references, descriptions, line number, debit/credit side, amount, memo and running balance.
- Preserves tenant-local inclusive date boundaries and posted/reversed journal basis. Enforces a 500-line hard cap with HTTP 422 instead of silently truncating; response uses attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Renderer/API tests cover tenant scope, response headers, missing accounts, invalid date ranges, empty activity and export limits. `docs/ACCOUNTING_REPORTS_API_V1.md` updated in the feature PR.
- Read-only management report; no FX conversion, cross-currency aggregation or statutory/tax compliance claim.


## Merged milestone: Financial Statement XLSX Exports v1 (PR #93)
- Merged to `main` as commit `3dfec2537115063fa6a1d372830034f9b9ac2774`.
- Tested PR head: `9b8134851dabeb052fc47bd78821478984b091dc`; all three required CI jobs passed in run [49869434900](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/49869434900).
- Adds tenant-scoped `GET /operator/reports/accounting/balance-sheet.xlsx?as_of=...`, `GET /operator/reports/accounting/income-statement.xlsx?date_from=...&date_to=...` and `GET /operator/reports/accounting/cash-flow-statement.xlsx?date_from=...&date_to=...`, protected by authenticated `billing:read` authorization.
- Reuses existing report calculations. Workbooks contain Report Info, Accounts or Cash Accounts, and Currency Totals worksheets.
- Monetary values are numeric Excel cells with four-decimal display precision. Currency totals remain separate; formula-leading untrusted text is stored as literal text.
- Enforces a 500-account/cash-account hard cap with HTTP 422 rather than silently truncating. Responses use safe XLSX attachment headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- Renderer/API tests added and `docs/ACCOUNTING_REPORTS_API_V1.md` updated. Read-only management reports; no FX conversion, cross-currency aggregation or statutory/tax compliance claim.


## Merged milestone: Scheduled Accounting Report Delivery v1 (PR #95)
- Merged to `main` on 2026-12-17 as commit `ac2a420f79a1168764c07c6d97a221e0c24ea62b`.
- Tested PR head: `0103a2f8ee03d2d5e3b8a1b993933f96ca8b50aa`; all three required CI jobs passed in run [50030982875](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/50030982875). Test suite: 595 passed; Ruff lint passed.
- Migration 0042 adds tenant-scoped recurring schedules and a separate durable report-delivery queue. The existing MFA/security notification outbox remains unchanged.
- API supports create/list/pause/resume/soft-delete schedules and tenant-scoped delivery history. Mutations use the existing Origin and CSRF guards and require `billing:read`.
- Supported reports: Balance Sheet, Income Statement and Cash Flow Statement, XLSX only. Daily, weekly and monthly schedules use an IANA timezone and local wall-clock time; monthly day is limited to 1..28. Reports cover the previous completed local calendar period.
- Recipients must be active members of the same tenant with a role that has `billing:read`. The API accepts operator user IDs only, and the worker rechecks membership and role before generation.
- Worker: `isp-radius-accounting-report-worker`; separate queue, fenced UUID leases, bounded exponential retry, dead-letter retention, append-only system audit events and stable delivery Message-ID. SMTP requires STARTTLS and certificate validation. Delivery is at-least-once.
- Deployment: `deploy/systemd/isp-radius-accounting-report-worker.service`; metrics bind to localhost port 9110. Prometheus scrape and alert rules are included.
- Tests cover timezone-aware recurrence, previous daily/weekly/monthly periods, schedule validation and tenant-scoped API behavior.
- Scope exclusions: arbitrary external recipients, CSV/PDF delivery, FX conversion and statutory/tax compliance.


## Merged milestone: Payment Gateway Adapter Conformance v1 (PR #97)
- Merged to `main` on 2026-12-17 as commit `82d36d5800d563a6d9aee937dda1351a148b8912`.
- Tested PR head: `bac16e4c9ee6a474e265f3e701c9632a140b7529`; all three required CI jobs passed in run [50052309772](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/50052309772): test suite, FreeRADIUS REST integration and Ubuntu 24.04 RADIUS package compatibility.
- Canonical `VerifiedGatewayEvent` validation now enforces bounded, non-empty, trimmed event/order/transaction identifiers, canonical statuses, finite positive Decimal amount, uppercase three-letter currency, timezone-aware occurrence timestamp and lowercase SHA-256 digest.
- The verifier contract and `docs/PAYMENT_GATEWAY_ADAPTER_CONFORMANCE_V1.md` require signature verification over exact raw bytes, authenticated signed timestamps, bounded replay windows, strict payload parsing, duplicate-key rejection where relevant, constant-time MAC comparison, server-side secret handling and sanitized deterministic test vectors.
- Payment processing must still validate the event against the server-created intent, tenant/provider/account binding, account-scoped order reference, exact amount/currency, expiry, account-scoped event identity and transaction reuse. Signature validity alone never authorizes ledger posting.
- Provider-neutral only. No concrete provider is certified and no sandbox interoperability is claimed. Tenant-scoped encrypted credential routing is implemented in merged PR #99; provider-specific verifier factories remain server-owned and none is registered by default.


## Merged milestone: Tenant-Scoped Payment Gateway Credentials v1 (PR #99)
- Merged to `main` on 2026-12-17 as commit `0b9c0680411986c7eb2aa8ef4b5f20ca50092b52`.
- Tested PR head: `edb7b5e230f0c9604f6e20054ee4eae7268b84af`; all three required CI jobs passed in run [50058285461](https://github.com/rajib217/ISP-Radius-Enterprise-V2-Global/actions/runs/50058285461): test suite (including PostgreSQL integration and Ruff), FreeRADIUS REST integration and Ubuntu 24.04 RADIUS package compatibility.
- Migration `0043_payment_gateway_credentials_v1.sql` adds globally unique provider/account aliases bound immutably to one tenant, append-only encrypted credential versions and an account-level active-version pointer.
- Credential bundles are encrypted with AES-256-GCM using fresh data keys wrapped by AWS KMS. The payment credential KMS encryption context is separate from the operator TOTP context; authenticated data binds tenant, provider, account alias and credential version. Configure `PAYMENT_GATEWAY_KMS_KEY_ID` and least-privilege KMS permissions.
- Operator API: `POST /operator/payment-gateway-accounts` creates or rotates credentials, `GET /operator/payment-gateway-accounts` lists metadata only, and `DELETE /operator/payment-gateway-accounts/{provider}/{account_key}` disables an account. Routes require `billing:gateway:manage`, MFA-verified operator session, CSRF/origin validation and immutable audit events. Secrets never appear in responses or audit metadata.
- Webhook route: `POST /webhooks/payments/{provider}/{account_key}`. Tenant resolution is server-owned and does not trust request body/query data. Provider verifier factories are registered by application code and receive decrypted credentials only in process memory. Webhook traffic is rate-limited by source and account.
- Payment intents, provider order references, event identities and external transaction identities are scoped to the exact gateway account. Integration tests cover cross-tenant alias collision, same-provider multiple merchant accounts, same order/event/transaction identifiers across different accounts, account disable and versioned reactivation.
- No concrete gateway adapter is included or certified. No checkout/session creation, payout/refund initiation or sandbox interoperability claim is added. Provider-specific official signing/replay test vectors and staging validation remain required before production onboarding.


## Payment gateway risk-review workflow (API v1 and notifications in progress)

- Migration 0044 provides `payment_gateway_risk_reviews`, a durable tenant-, provider- and merchant-account-scoped queue for provider-validated risk-level-1 transactions. It stores normalized evidence metadata and a payload digest, never raw IPN bodies or merchant credentials.
- Validation IDs and external transaction IDs are unique within the exact merchant account. Provider evidence and intent binding are immutable; queue rows cannot be deleted.
- The database permits only `pending -> approval_pending -> cleared/rejected`. The requester and deciding operator must be different.
- PR #104 merged the persistence foundation. The current follow-up branch `feature/payment-gateway-risk-review-api-v1` adds tenant-scoped queue/detail APIs, MFA-protected request/decision actions, Origin/CSRF checks, role permission and append-only audit events.
- A cleared review explicitly does not confirm the payment intent, create a payment, post a ledger entry or credit subscriber balance. Controlled release through the existing verified-payment processor remains a separate milestone.
- PR #105 merged the tenant-scoped queue/detail APIs, MFA-protected request/decision actions, Origin/CSRF checks, role permission and append-only audit events. The follow-up branch adds deduplicated durable notifications to active owner/admin/billing reviewers and the original requester through the existing leased SMTP worker. Migration 0045 extends the outbox event allowlist. Controlled ledger release and SSLCommerz-specific checkout/IPN lifecycle routes remain open. SSLCommerz stays disabled pending official sandbox certification.


## Controlled payment gateway risk release (PR in progress)
- PR #106 merged as `cbc5de5f2c268e70b1874c8814dfd9ec80d7edb5`; durable notifications now cover risk-review requested, cleared and rejected events.
- The active branch `feature/payment-gateway-controlled-risk-release-v1` adds migration 0046 and an MFA/CSRF/Origin-protected release endpoint for cleared reviews.
- Release constructs a deterministic review-scoped `VerifiedGatewayEvent` from server-stored immutable evidence. Clients cannot submit or override provider, account, order, transaction, amount, currency, timestamp or digest.
- The existing verified-payment processor is the only ledger boundary. It locks the intent and review, rejects ordinary webhook confirmation when a risk-review row exists, validates the exact approved evidence, then posts the payment and atomically marks the review released.
- Migration 0046 adds a one-time release marker and a database trigger that verifies the linked payment matches the review's tenant, provider, merchant account, intent, transaction, amount and currency. Release is idempotent and audited.
- This release path does not yet create risk-review rows or provide SSLCommerz IPN intake. Provider-specific validation, risk-review creation, customer data/checkout lifecycle, official sandbox certification and production enablement remain separate gates.


## SSLCommerz validated IPN intake (PR in progress)
- PR #107 merged as `4494aafa7a9c5968952b688850afe63992e2543c`; cleared risk reviews now release through the existing verified-payment processor with database-enforced evidence matching.
- Active branch `feature/sslcommerz-ipn-risk-review-v1` adds the dedicated `POST /webhooks/payments/sslcommerz/{account_key}` form-IPN route. It rate-limits traffic, resolves the active merchant account, decrypts only the active KMS-backed credentials and calls the official Order Validation API.
- Risk level 1 creates a durable review from normalized immutable evidence and does not post a payment. Risk level 0 creates a canonical verified event and calls the existing processor. Raw IPN bodies and merchant secrets are not persisted.
- SSLCommerz `tran_date` in the documented naive local format is interpreted as `Asia/Dhaka`; explicit timezone offsets are normalized to UTC and unsupported naive formats are rejected.
- The operator payment-intent endpoint now permits server-owned SSLCommerz intents even though the generic HMAC verifier registry does not apply to SSLCommerz form IPNs.
- Hosted checkout creation, operator-supplied contact input and platform callback URL configuration are implemented on the active branch. Persistent verified subscriber contact fields, full PostgreSQL end-to-end provider fixtures and official sandbox certification remain open. SSLCommerz remains disabled for live production use until those gates pass.


## SSLCommerz hosted checkout (implementation branch)
- PR #108 merged the dedicated validated SSLCommerz form-IPN route and durable risk-review intake.
- Active branch `feature/sslcommerz-hosted-checkout-v1` adds migration `0047_payment_gateway_checkout_sessions_v1.sql` and the authenticated operator endpoint `POST /operator/payment-intents/{intent_id}/sslcommerz-checkout`.
- Checkout creation uses a pending tenant-owned intent, active merchant credential version and server-side amount/order/currency/subscriber name. The request cannot supply amount, order reference, account, environment or callback URLs.
- Callback URLs derive only from `SSLCOMMERZ_PUBLIC_BASE_URL`, which must be HTTPS. Browser success/fail/cancel returns never confirm payment; only validated IPN can reach the verified-payment processor.
- One durable checkout session is allowed per intent. A short lease serializes concurrent creation. Safe retries return the same URL; ambiguous timeouts or crashes become `unknown` and are not blindly retried.
- Subscriber email and phone are stored in a tenant-scoped KMS-encrypted profile. Both channels require one-time challenge verification before SSLCommerz checkout; checkout requests cannot override contact values and persist only a digest plus contact version.
- `SSLCOMMERZ_LIVE_ENABLED` defaults to false. Live merchant traffic remains blocked until official sandbox certification and explicit production approval.
- Remaining: full PostgreSQL IPN/risk-review lifecycle certification tests, official SSLCommerz sandbox certification and operational reconciliation runbook.

## SSLCommerz hosted checkout hardening (PR #109 and follow-up)

- PR #109 adds authenticated hosted-checkout creation, server-owned payment intent facts, KMS-backed merchant credentials, platform-owned HTTPS callbacks, durable one-session-per-intent state, exact credential-version binding and safe handling of uncertain provider outcomes.
- Browser return routes are informational only. Only the server-validated SSLCommerz IPN can reach the verified-payment processor. Risk-level-1 evidence remains held for review and is never automatically posted.
- Live SSLCommerz traffic remains disabled by default. Do not enable it before official sandbox certification, reconciliation readiness and explicit production approval.
- Follow-up PostgreSQL integration coverage now exercises the migration 0047 checkout-session table, tenant-bound merchant account, pending payment intent, creation reservation, successful provider-session persistence, idempotent retry, changed-contact rejection and terminal-record immutability.
- Subscriber email/phone profiles and a genuine verification workflow remain outstanding. Operator-supplied checkout contact values are validated and digest-bound to the checkout attempt, but are not verified subscriber identity.
- Remaining certification work: full PostgreSQL IPN/validation/risk-review/controlled-release lifecycle, real SSLCommerz sandbox scenarios, redacted evidence capture and reconciliation runbook.

## Subscriber contact profile foundation (migration 0048)

- Adds tenant-scoped subscriber contact profiles with AES-256-GCM envelope encryption and a dedicated AWS KMS encryption context.
- Operator contact reads return masked email/phone only. Profile writes are audited without copying PII into audit metadata.
- Contact changes rotate the authenticated encryption version and clear any prior email/phone verification timestamps.
- Verification timestamps cannot be set by ordinary profile writes. A separate challenge delivery and confirmation workflow remains outstanding.
- SSLCommerz checkout still accepts operator-supplied contact details and does not treat these profile records as verified identity. Do not enable live payment processing.

## Subscriber contact verification workflow (migration 0049)

- Adds tenant/subscriber/channel/contact-version-bound eight-digit verification challenges.
- Challenge digests are HMAC-SHA256 with a shared server-side pepper; delivery codes are KMS envelope-encrypted at rest.
- Codes expire after ten minutes, allow five attempts and are limited to three challenge issuances per subscriber/channel per hour.
- Durable worker leases support SMTP email and an optional fixed HTTPS JSON SMS provider contract. Delivery is at-least-once and logs never include PII or codes.
- Successful challenges are one-time and update only the matching channel verification timestamp. Any contact profile change cancels outstanding challenges and clears both verification timestamps.
- SMS remains inactive until a compatible provider URL/token is configured. SSLCommerz checkout still needs a separate change to require and use verified profile contacts.

## SSLCommerz checkout now requires verified subscriber contacts (migration 0050)

- Checkout requests no longer accept email or phone values. The API loads the subscriber's encrypted profile and requires both channel verification timestamps.
- The checkout digest is derived server-side from the decrypted verified profile. Checkout sessions persist only the digest and exact contact version, never contact PII.
- Database insert guards verify the exact contact version and both verified channels. Contact edits invalidate any in-progress checkout session to `unknown`; existing created sessions remain immutable.
- A final API state check prevents provider calls when a contact edit has already invalidated the reservation. A race during the provider call leaves an uncertain session for reconciliation, never a returned checkout URL.
- Remaining payment gates: official SSLCommerz sandbox certification, lost-IPN/timeout recovery evidence and explicit live-mode approval. SSLCOMMERZ_LIVE_ENABLED remains false.

## SSLCommerz PostgreSQL IPN lifecycle coverage

- Adds a real PostgreSQL/TestClient integration through the dedicated SSLCommerz IPN route using deterministic Order Validation API fixtures.
- Covers risk-level-0 payment posting and duplicate IPN idempotency.
- Covers risk-level-1 durable hold with no payment posting, distinct-operator review request and decision, controlled release, duplicate release and duplicate post-release IPN.
- Checks exactly one payment is posted for each successful provider transaction.
- Adds a provider sandbox certification and reconciliation runbook. Actual official sandbox certification remains pending an authorized SSLCommerz merchant account and observed provider test results.


## Payment gateway reconciliation operations v1 (design branch)
- Branch `feature/payment-gateway-reconciliation-operations-v1` records the shared recovery contract in `docs/PAYMENT_GATEWAY_RECONCILIATION_OPERATIONS_V1.md`.
- The design covers lost callbacks, pending/unknown provider outcomes, checkout uncertainty, durable reconciliation jobs, fenced leases, bounded retries, dead-letter handling, tenant-scoped operator actions and sanitized observability.
- Provider settlement queries must use server-owned intent/account/environment facts and exact amount/currency/order matching. Only the existing canonical verified-event processor may post payment and ledger effects.
- The durable reconciliation queue and worker foundation are merged in PRs #118–#127. SSLCommerz's authoritative query adapter is merged in PR #120. Stripe's authoritative query adapter is merged in PR #132; bKash's authoritative Query Payment adapter is merged in PR #133. All three providers use exact-provider leasing and the canonical verified-event processor. Official merchant sandbox evidence and production approvals remain outstanding.
- Stripe and bKash checkout integrations are merged in PRs #129 and #130 with migrations 0053–0055. Their live-mode gates remain closed pending authorized merchant certification and signoff. Nagad remains blocked on its current official merchant guide and sandbox access.


## Payment reconciliation implementation (merged PRs #118–#127)

- Migration 0052 adds the tenant-scoped durable reconciliation queue, exact intent/account binding, append-only attempts, UUID lease tokens and monotonic fencing generations.
- Provider leasing and expired-lease recovery are filtered to the immutable server-owned registry for SSLCommerz, Stripe and bKash. PostgreSQL integration tests now prove a provider-only worker cannot consume or reset another provider's jobs, including bKash.
- The authenticated operator reconciliation endpoint queues work only; it never confirms payment. The worker records queue outcomes only and cannot write payment or journal rows.
- The SSLCommerz Transaction Query adapter performs provider query and Order Validation, decrypts the exact active tenant/account credential version through KMS, holds risk-level-1 evidence, and sends risk-level-0 events through the canonical verified-payment processor.
- The worker CLI requires explicit SSLCommerz enablement and startup-valid KMS configuration. Prometheus health/queue metrics bind to loopback by default.
- PR #134 adds a hardened systemd unit and a root-owned environment template for the reconciliation worker. The service is not enabled by default; provider registration and live-mode approval remain separate controls.
- PostgreSQL integration coverage verifies concurrent SKIP LOCKED leases, provider-scoped recovery and fencing for all three provider queue types, duplicate enqueue, tenant binding, SSLCommerz encrypted credential decryption, risk-review idempotency, canonical payment posting, duplicate events and worker dispatch isolation. Stripe and bKash adapters are also exercised against PostgreSQL with encrypted credentials, durable checkout sessions, canonical payment posting and duplicate reconciliation using controlled provider responses. These fixtures do not replace official merchant sandbox certification.
- Official SSLCommerz sandbox lost-callback certification and explicit production approval remain outstanding. `SSLCOMMERZ_LIVE_ENABLED=false`.

## Stripe Checkout integration (merged PR #129)

- The server-owned Checkout Session/PaymentIntent/Charge reconciliation adapter is merged in PR #132. `STRIPE_LIVE_ENABLED=false` remains mandatory until eligible-merchant sandbox certification and explicit approval.

- Stripe Checkout session persistence is tenant-scoped and bound to the exact payment intent, merchant account, credential version and verified subscriber-contact version.
- Signed raw-body webhook intake validates signature timestamp, account, provider object, tenant, intent, order, amount and currency before canonical payment processing.
- Distinct Stripe event IDs for the same provider transaction remain idempotent at the canonical processor.
- Migration 0053 follows reconciliation migration 0052. Stripe live processing remains disabled. Direct onboarding is not available to Bangladesh-registered businesses; only an eligible authorized merchant may certify test mode.

## bKash Tokenized Checkout integration (merged PR #130)

- The server-owned Query Payment reconciliation adapter is merged in PR #133. `BKASH_LIVE_ENABLED=false` remains mandatory until authorized merchant sandbox certification and explicit approval.

- Migration 0054 stores tenant-scoped Tokenized Checkout sessions bound to pending BDT intents, active merchant credentials and verified contact versions.
- Migration 0055 stores access/refresh tokens only as KMS envelope-encrypted data, with PostgreSQL advisory-lock coordination and fenced refresh leases.
- Browser return parameters are untrusted hints. Settlement requires server-side Execute/Query reconciliation against the exact payment ID, transaction ID, invoice/order reference, amount, BDT currency and merchant account.
- Official merchant sandbox certification, lost-response/Execute-Query recovery evidence and explicit production approval remain outstanding. BKASH_LIVE_ENABLED remains false.


## Reconciliation match activity history workspace (merged PR #146)
- PR #146 merged the read-only matching activity history to `/reconciliation`.
- The UI reads the existing tenant-scoped `GET /operator/reconciliation/statements/{batch_id}/match-events` endpoint and shows the latest 100 append-only events with timestamp, event type, statement line, payment/refund source, actor and reason.
- The API client has typed match-event models; detail loading is cancelled when the selected batch changes. No match, unmatch, auto-match or close controls were added.
- Contract documentation: `docs/FRONTEND_RECONCILIATION_MATCH_HISTORY_V1.md`; automated frontend contract test: `frontend/tests/operator-reconciliation-history.test.mjs`.
- This feature does not change backend accounting or reconciliation state.


## Operator refund ledger workspace (merged PR #147)
- PR #147 merged the read-only `/refunds` workspace.
- The page selects a confirmed payment, then reads its server-authoritative credit balance and existing tenant-scoped posted refund history endpoint.
- Refund records display timestamp, amount, channel, external reference, reason, operator identifier and compensating journal identifier. Approval requests remain in the separate Refund approvals workspace.
- Typed API models, frontend contract tests and `docs/FRONTEND_OPERATOR_REFUND_LEDGER_V1.md` document the read-only boundary.
- No backend accounting or refund lifecycle behavior is changed.


## Operator general ledger workspace (merged PR #148)

- PR #148 merged the read-only `/general-ledger` account activity workspace and `/ledger/journals/{journal_id}` detail route.
- The workspace loads chart-of-accounts entries from the tenant-scoped trial-balance report, then reads the selected account's paginated journal activity and server-calculated opening, running and closing balances.
- PDF, CSV and XLSX exports use the existing 500-line bounded backend endpoints. Journal references open immutable journal detail with all debit/credit lines and reversal metadata.
- Frontend contract tests and `docs/FRONTEND_OPERATOR_GENERAL_LEDGER_V1.md` document the permission, tenant, accounting and read-only boundaries.


## MS-CHAPv2 verifier investigation update (PR #153 merged)

- Samba AD remains the selected first non-production authority. The isolated topology is three disposable VMs: two independent Samba AD DCs for synthetic tenants A and B, plus a separate Ubuntu Server 24.04 LTS amd64 RADIUS node. The two domains must have no trust relationship.
- PR #152 merged the corrected three-VM lab topology and helper-transport security gate.
- PR #153 merged an Ubuntu 24.04 CI source-evidence workflow. The successful run retrieved the exact source package matching the installed binary: FreeRADIUS `3.2.5+dfsg-3~ubuntu24.04.4` on amd64. The source changelog version matched the binary package version. Samba/winbind packages in that run were `2:4.19.5+dfsg-4ubuntu9.12`.
- CI preserved source archive SHA-256 checksums and the Debian patch series in the `ubuntu-24.04-freeradius-source-transport-inspection` artifact. This is evidence collection, not a compatibility verdict. The report is being expanded with contextual excerpts around helper execution and transport references, including Debian packaging patches.
- Public FreeRADIUS module documentation describes a conventional `ntlm_auth` command template that places username, challenge and NT response in command arguments. This remains a security warning, not approval for use. Exact package source review and process-visibility testing are required before choosing any helper transport.
- Exact package review must still be followed by process-visibility and server-resolved identity-handoff tests against the installed package. Stdio remains an adapter candidate only; do not claim native `rlm_mschap` support without package-matched proof.
- No runtime authentication code, schema, FreeRADIUS production policy or credentials were changed. PAP/Argon2id remains the only production-enabled method; CHAP, MS-CHAPv2 and EAP methods remain disabled.


## Exact FreeRADIUS source evidence collection (PR #153 merged)

- CI runs `scripts/inspect_freeradius_source_transport.sh` on Ubuntu 24.04 amd64 after installing the distribution package.
- The script enables source repositories only on the ephemeral runner, downloads the exact source version matching the installed `freeradius` binary, verifies the source changelog version, and records the Debian patch series and archive SHA-256 checksums.
- The successful PR #153 run confirmed binary/source version `3.2.5+dfsg-3~ubuntu24.04.4`; the source artifact is retained by the workflow for manual review. The next update adds contextual excerpts around helper execution and transport references, including Debian packaging patches.
- Manual review of the exact package artifact shows the normal `AUTH_NTLMAUTH_EXEC` authentication path calls `radius_exec_program` and expects `NT_KEY:`; it does not use `ntlm-server-1` stdio. A separate `ntlm-change-password-1` pipe path is for password changes only. The exact matching `src/main/exec.c` source parses command templates into `argv[]` and launches with `execve(argv[0], argv, envp)`. Thus challenge/response values expanded into configured helper arguments are visible in the child argument vector and process inspection. The command-line helper template is not acceptable for this project.
- Native `ntlm-server-1` MS-CHAP authentication support is not established. Runtime process-visibility, server-resolved principal handoff and isolated Samba domain tests remain separate gates.
- No production authentication behavior is changed.


## Test-only Samba helper framing contract (PR #158 merged)

- Added `tests/test_ntlm_server_1_protocol_contract.py` as a test-only framing harness for the documented `ntlm-server-1` stdio request shape.
- The harness uses Base64 for every dynamic field, enforces an 8-byte MS-CHAPv2 LANMAN challenge and 24-byte NT response, bounds the request, terminates with the protocol period, and tests newline-injection resistance.
- A mock child-process test verifies that only the fixed helper-protocol selector is passed in argv while request data is delivered on stdin. It does not execute Samba, contact winbind, implement cryptography or enable any production authentication path.
- Real Samba helper interoperability, exact output/exit semantics, timeout behavior and tenant-safe principal handoff remain isolated-lab gates. PAP/Argon2id remains the only production-enabled method.


## Test-only helper failure-boundary coverage (PR #159 merged)

- Extends the mock harness to cover helper denial, unexpected exit codes and timeout behavior. The test runner returns only a boolean outcome and does not expose child stdout/stderr.
- These are mock-process boundary tests only. They do not prove real Samba/winbind behavior or change production authentication.


## PR #159 verification result

- PR #159 merged after all four CI jobs passed: Python/PostgreSQL tests, frontend quality, FreeRADIUS REST/PAP integration, and Ubuntu 24.04 package/source inspection.
- Python suite: 995 passed, 5 warnings. Ruff: all checks passed.
- The source-inspection script now scopes contextual grep output to the exact `rlm_mschap.c` and `src/main/exec.c` execution paths plus documentation and Debian packaging patches, avoiding an unbounded scan of the entire source tree.
- The test-only helper harness covers success, explicit denial, unexpected exit status, timeout, Base64 request framing, newline injection, and stdin/argv separation. No production authentication capability was enabled.


## Exact Ubuntu 24.04 FreeRADIUS source review (PR #161 merged)

- CI source artifact identifies the package as `3.2.5+dfsg-3~ubuntu24.04.4` (binary and source versions match).
- In the exact source, normal `AUTH_NTLMAUTH_EXEC` authentication calls `radius_exec_program`; the shared executor expands the command to `argv[]` and launches with `execve`. Dynamic challenge/response arguments are therefore process-argument-visible and this invocation design is rejected.
- The stdin/stdout helper exchange found in `rlm_mschap.c` is for MS-CHAPv2 password change via `ntlm-change-password-1`, not normal MS-CHAPv2 authentication via `ntlm-server-1`.
- The existing test-only `ntlm-server-1` framing harness is not evidence of native FreeRADIUS compatibility. A separately reviewed fixed-protocol adapter or alternate integration design remains a lab gate.
- No production auth changes, helper runtime, schema changes or FreeRADIUS policy changes were made.


## Exact Samba helper source inspection (PR #162 merged)

- CI retrieves the exact Ubuntu 24.04 amd64 Samba source matching installed `samba-common-bin` and `winbind` packages.
- The report indexes both `manage_ntlm_server_1_request` and `manage_ntlm_change_password_1_request` from `source3/utils/ntlm_auth.c`, including response fields, helper termination, session-key requests and privileged winbind requirements.
- Static source review is not runtime compatibility evidence. No adapter or production authentication path is implemented or enabled.


## Exact Samba helper response contract (PR #163 merged)

- PR #162's Ubuntu 24.04 amd64 source artifact matched Samba binary/source version `2:4.19.5+dfsg-4ubuntu9.12`.
- The exact source maps `ntlm-server-1` to a handler separate from `ntlm-change-password-1`. The normal handler accepts the documented challenge/response and identity fields, but also accepts a legacy plaintext `Password` field that this project must never send.
- The handler returns an explicit `Authenticated: Yes/No`, optional error text, optional requested session keys and a period terminator. The test-only parser now requires a single explicit `Authenticated: Yes`, valid framing and known fields, validates optional key shapes without returning key bytes, and fails closed on malformed or ambiguous output.
- Process exit status is transport/process lifecycle only, not the per-request authentication verdict. The test harness names now reflect that distinction.
- No production helper client, credentials, schema, or authentication policy is implemented.


## Samba ntlm-server-1 wire encoding correction (PR #164 merged)

- Exact Samba source shows `::` fields are Base64-decoded before `LANMAN-Challenge` and `NT-Response` are parsed as hexadecimal text.
- The test-only request builder now sends Base64(ASCII-hex(challenge/response)), not Base64(raw binary). The strict parser verifies 8-byte challenge and 24-byte MS-CHAPv2 response after both decoding steps.
- Added malformed hex and wrong-length tests. This corrects the mock protocol contract only; no production helper or authentication path is enabled.


## PR #163 and #164 verification result

- PR #163 added strict test-only response framing and clarified that child process exit status is not a per-request authentication verdict. The exact Samba handler is now included in the source inspection artifact.
- PR #164 corrected the request wire format: challenge and NT response are ASCII hex strings, then Base64-encoded for the `::` protocol fields. The test parser decodes Base64 then hex and enforces exactly 8 challenge bytes and 24 MS-CHAPv2 response bytes.
- Latest CI after PR #164: 1001 Python tests passed, 5 warnings; Ruff passed; frontend quality, FreeRADIUS REST/PAP integration, and Ubuntu 24.04 package/source inspection all passed.
- Source-level package evidence is complete for the inspected Ubuntu package versions. Runtime Samba/winbind interoperability, process visibility, session-key/MPPE requirements and tenant-safe principal handoff remain unverified lab gates. No production authentication changes have been made.

## MS-CHAPv2 source/protocol gate status (PRs #161–#165 merged, 2027-01-02)

- Exact Ubuntu 24.04 amd64 FreeRADIUS source review and exact Samba 4.19.5 source review are complete for the package versions recorded in the CI artifacts. These are static source findings, not runtime interoperability evidence.
- Samba `ntlm-server-1` request framing is documented in the test-only contract: dynamic fields are Base64 encoded; challenge and NT response values use Base64(ASCII-hex(binary)); the MS-CHAPv2 boundary requires an 8-byte challenge and exactly 24-byte response. The legacy plaintext `Password` field is prohibited.
- The test-only response parser requires one explicit `Authenticated: Yes` result and a final period terminator, rejects malformed/ambiguous output, and does not expose diagnostic text or session-key values. Process exit status is treated separately from the per-request verdict.
- No production helper client, adapter, schema, API, credential field, FreeRADIUS policy or directory integration has been added. PAP/Argon2id remains the only production-enabled subscriber authentication method; CHAP, MS-CHAPv2 and EAP remain disabled.
- The next MS-CHAPv2 gate is runtime validation in a disposable isolated three-VM lab (two independent synthetic Samba AD authorities and one clean Ubuntu Server 24.04 amd64 RADIUS node). Do not provision the lab on the user's WSL host or assume the lab exists. Until that gate is available, continue only safe documentation, static tests and non-production planning.
