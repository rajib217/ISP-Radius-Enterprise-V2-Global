# Billing and Financial Workflow Design v1

Last reviewed: 2026-12-07

## 1. Purpose and scope

Define the financial domain boundary and release controls for a multi-tenant ISP billing platform. This document is a design and gap assessment, not a claim that invoice, payment, refund or ledger workflows are already implemented.

The first implementation must support recurring subscriber billing, manual and gateway payments, partial payments, advance balances, refunds, receipts, adjustments and auditable double-entry posting. It must remain safe under retries, concurrent requests, duplicate gateway callbacks and tenant isolation.

## 2. Existing V2 foundation observed

The current baseline migration `0001_core.sql` already creates:
- Tenant-scoped chart of accounts with account types asset, liability, equity, revenue and expense.
- Journal entry headers with draft, posted and reversed states, tenant-scoped references and a self-reference for reversals.
- Journal lines with debit/credit side, positive fixed-precision amount and currency.
- A deferred constraint trigger that rejects a posted journal with fewer than two lines, more than one currency or unequal debit and credit totals.
- A trigger preventing journal-line insert/update/delete when the parent journal is posted or reversed.

The usage metering migration records tenant-scoped usage deltas linked to accounting events. The current schema includes migrations 0028 ledger integrity hardening, 0029 Invoice Engine v1, 0030 Payment Intake v1, 0031 Payment Allocation/Reversal v1, 0032 Refund Recording v1, 0033 Credit Note v1, 0034 Debit Note v1, 0035 Payment/Refund Receipts v1, 0036 Bank Statement Reconciliation v1 and 0037 Fiscal Period Close v1 and 0038 Fiscal Period Closing Entries v1 (PR #39) and 0039 Cash Flow Statement v1 (PR #41). Accounting reports, balance sheet reporting, optional closing-entry support and direct-method cash-flow reporting are merged. Tax, FX, statutory compliance and full bank opening/closing-balance reconciliation remain pending.

This is a baseline capability inventory, not a complete audit of every source file or runtime path.

## 3. Required bounded domains

Keep the following records separate. Do not use a mutable invoice balance as the accounting source of truth.

1. **Invoice**: tenant, subscriber, immutable invoice number, issue/due/service period, currency, status and totals.
2. **Invoice line**: description snapshot, quantity, unit price, tax/discount components and line total. Preserve plan/name/price snapshots so later plan edits do not rewrite old invoices.
3. **Payment**: money received, payer/channel, external transaction reference, received timestamp, currency, status and idempotency identity.
4. **Payment allocation**: explicit many-to-many allocation of a payment to one or more invoices, with amount and currency. Partial allocation is allowed. Unallocated value is customer credit, not revenue.
5. **Refund**: a separately authorized outgoing-money event linked to the original payment and, where relevant, its allocations. A refund never edits or deletes the original payment.
6. **Credit/debit adjustment**: separately approved document that changes the amount owed and has a reason, actor and audit trail.
7. **Receipt**: immutable evidence of a successful payment or refund, with stable number and reprint support.
8. **Journal**: immutable posted double-entry accounting evidence, linked to the business event that generated it.

## 4. Posting rules

Use tenant-configured accounts and posting profiles. Account names and codes are configuration, not hard-coded business logic.

| Business event | Debit | Credit |
|---|---|---|
| Invoice issued, before tax | Accounts receivable | Service revenue |
| Tax charged, if applicable | Accounts receivable | Tax payable |
| Payment received | Cash/bank/payment clearing | Customer credit or accounts receivable |
| Payment allocated to an invoice | Customer credit liability | Accounts receivable |
| Refund paid | Customer credit liability or refund/contra-revenue account, according to original posting policy | Cash/bank/payment clearing |
| Approved write-off | Bad-debt expense | Accounts receivable |
| Credit note | Contra-revenue / tax adjustment accounts | Accounts receivable |

The exact account treatment for advance receipts, gateway fees, tax, withholding, reseller collections and chargebacks must be configurable and approved before implementation. A gateway callback is not itself proof that funds settled to the bank.

Every posted journal must balance in one currency. Foreign-currency support requires explicit exchange-rate source, rate timestamp, functional currency, realized/unrealized FX treatment and rounding policy; do not silently mix currencies in one journal.

## 5. State machines and invariants

### Invoice
- Draft -> issued -> partially_paid -> paid.
- Issued invoices may become void only through a controlled void workflow before settlement; after settlement use credit notes or adjustments.
- Overdue is a derived state based on due date and outstanding amount, not a destructive status update.
- Issued line items, invoice number, currency and totals are immutable. Corrections use credit/debit notes or a replacement invoice with an audit link.
- Outstanding = issued total + debit adjustments - credit adjustments - valid allocations. Never accept a client-supplied balance.

### Payment
- Pending -> confirmed -> partially_allocated / allocated.
- Failed, cancelled, reversed and refunded states are distinct.
- Gateway callbacks are authenticated, signature-verified, amount/currency/order-verified and idempotent.
- A duplicate callback returns the original outcome without creating another payment or journal.
- Manual payment entry requires an authorized operator, reference/reason and audit event. High-risk reversal/refund requires step-up MFA and optionally dual control.

### Allocation
- Allocation amount must be positive and cannot exceed the payment's remaining allocatable amount or invoice outstanding amount.
- Payment and invoice must belong to the same tenant and currency unless an explicit FX conversion workflow exists.
- Concurrent allocations must lock the payment and invoice rows (or use an equivalent serializable/conditional update strategy) to prevent over-allocation.
- Allocation reversal is a new compensating event; do not delete historical allocation records.

### Refund
- Refund amount cannot exceed the remaining refundable amount of the original confirmed payment.
- Refund is idempotent and linked to the original payment and provider refund reference.
- Refund initiation and refund settlement are separate states.
- A refund cannot silently reopen or mutate an issued invoice; issue a credit note where accounting policy requires it.

### Journal
- Draft entries can be edited only by authorized service code.
- Posting is transactional and requires at least two lines, one currency and equal debit/credit totals.
- Posted journals and their lines are immutable. Corrections use a linked reversing journal and a new replacement entry.
- Journal source type + source ID + posting purpose must be unique per tenant to prevent duplicate posting.
- Posting must use server-derived tenant, actor and source identity. Never trust tenant IDs or account IDs supplied without authorization.
- Journal references are stable and unique within tenant.

## 6. Data and database controls required before implementation

The next implementation design must include:
- Tenant-composite foreign keys for every tenant-owned relationship.
- Unique tenant-scoped invoice number, receipt number and idempotency key.
- Unique provider + provider-transaction identity, with verified callback payload digest and safe retention policy.
- Exact `NUMERIC` money types; never floating point.
- Explicit currency on every monetary document and line.
- Database-enforced positive amounts, valid states, bounded text and ordered timestamps.
- Append-only event history for issue, payment confirmation, allocation, reversal, refund, credit note and journal posting.
- Row locks or equivalent concurrency controls for payment allocation and refund limits.
- Transactional outbox for external gateway/refund/notification side effects; no network call inside a database transaction.
- Least-privilege app role; only migration role can alter schema.
- No card PAN, CVV, bank credentials, gateway secrets or raw authentication tokens stored in financial records or logs.

Existing journal constraints should be reviewed and hardened before financial posting is enabled. In particular, verify account/line currency consistency, posted-header mutation rules, reversal semantics, source-event uniqueness, and that no later line mutation can invalidate a previously posted balance.

## 7. API contract direction

Implemented operator billing endpoints and planned later workflow endpoints:

- `POST /operator/invoices/drafts`
- `POST /operator/invoices/{invoice_id}/issue`
- `GET /operator/invoices` and `GET /operator/invoices/{invoice_id}`
- `POST /operator/payments/manual` and `POST /operator/payment-intents`
- `POST /operator/payments/{payment_id}/allocations` and `POST /operator/payments/{payment_id}/allocations/{allocation_id}/reverse`
- `POST /operator/payments/{payment_id}/refunds/manual` and `GET /operator/payments/{payment_id}/refunds` (refund recording under review)
- `POST /operator/invoices/{invoice_id}/credit-notes` and `GET /operator/invoices/{invoice_id}/credit-notes` (credit note implementation under review)
- `GET /operator/receipts/{receipt_id}` (planned)
- `GET /operator/ledger/journals` and `GET /operator/ledger/journals/{journal_id}` (planned)

All mutation requests require authenticated operator session, tenant derived from that session, CSRF protection, centralized RBAC, idempotency where retries are possible, audit events and rate limits. Gateway webhooks use a separate server-to-server authentication and replay-protection contract, not browser session auth.

## 8. Minimum acceptance test matrix

- Tenant A cannot read, issue, allocate, refund or reverse tenant B records, even with guessed UUIDs.
- Invoice totals are deterministic across quantity, discount, tax and rounding edge cases.
- Issued invoices cannot be edited or deleted.
- Partial payment updates outstanding correctly; excess funds remain customer credit.
- Two concurrent allocation attempts cannot over-allocate one payment or invoice.
- Duplicate payment request and duplicate gateway callback create exactly one payment and one posting.
- Wrong provider, transaction reference, amount, currency, signature or order identity is rejected and audited without leaking secrets.
- Failed/pending callbacks never create a confirmed receipt or posted payment journal.
- Refund retry cannot pay out twice; total settled refunds never exceed captured funds.
- Reversals create compensating records and preserve original history.
- Every posted journal balances exactly in one currency; unbalanced, single-line, zero-line and mixed-currency journals fail.
- Posted journal header/lines cannot be edited or deleted by app role.
- Source-event uniqueness prevents double posting under concurrent workers.
- Gateway timeout/outage is recoverable through idempotent retry and reconciliation.
- Receipt numbering and invoice numbering remain unique under concurrent creation.
- Audit history records actor, tenant, source, reason, timestamp and correlation ID without storing secrets.

## 9. Implementation sequence

1. [x] Audit and harden the existing chart-of-accounts/journal foundation, including account currency, immutable posting and exact reversal invariants (migration 0028, merged PR #22).
2. [x] Implement invoice and invoice-line domain, immutable issue snapshot, invoice API and atomic journal posting (migration 0029, PR #23 merged; CI run #618 green).
3. [x] Implement payment capture/manual entry and idempotent provider callback intake (migration 0030, PR #24 merged; CI run #653 green).
4. [x] Implement allocation, customer-credit ledger and partial allocation reversals with concurrency tests (migration 0031, PR #26 merged; CI run #702 green).
5. [x] Implement immutable refund recording against unallocated customer credit (migration 0032, PR #27 merged; CI run #742 green). External payout initiation remains separate.
6. [x] Implement credit notes against outstanding, tax-free invoices (migration 0033, PR #28 merged; CI run #767 green).
7. [x] Implement debit notes against issued, tax-free invoices (migration 0034, PR #29 merged; CI run #791 green).
8. [x] Implement immutable payment and refund receipts (migration 0035, PR #30 merged; CI run #819 green). PDF generation and delivery remain separate.
9. [x] Implement canonical bank-statement import, exact matching, match history and batch close (migration 0036, PR #31 merged).
10. Add operator API contracts and frontend integration only after backend behavior is stable.
11. Add migration/backup/restore/upgrade tests before production release.

## 10. Release gate

Financial workflows are not production-ready until the database invariants, tenant-isolation tests, concurrency tests, duplicate-delivery tests, journal reconciliation, audit review, backup/restore and operator authorization tests pass on PostgreSQL 16+.

This design does not assert compliance with any jurisdiction-specific tax, accounting or payment regulation. Tax rules, invoice fields, retention periods and financial reporting requirements must be confirmed for each deployment jurisdiction before enabling those features.


## Invoice Engine v1 implementation status (2026-12-05)
The initial runtime milestone was merged to `main` in PR #23. CI run #618 passed all required jobs. It includes draft creation, issue, detail and bounded list endpoints under `/operator/invoices`; all routes reuse the existing tenant-bound operator session, billing RBAC and CSRF/origin protections. Staging acceptance and tenant posting-profile setup remain release gates.

Invoice drafts use an `Idempotency-Key` header and a stored request digest bound to the authenticated operator. Reusing the key for a different request is rejected. Service-plan/customer snapshots are refreshed from tenant-owned records at issue time. Invoice numbering is allocated atomically per tenant and year.

Issuing an invoice requires a tenant/currency `invoice_posting_profiles` row. The configured receivable account must be an active asset account and the service revenue account an active revenue account. Invoice issue creates and posts the balanced journal in the same PostgreSQL transaction before freezing the invoice. Non-zero tax rates are rejected by the operator API until jurisdiction-specific tenant tax policy is implemented. Payment intake is now a separate in-progress milestone; allocation, refunds, credit notes, receipts and voiding remain out of scope for Invoice Engine v1.


## Payment Intake v1 implementation status (2026-12-05)
Manual payment intake and a provider-neutral gateway event processor were merged in PR #24. Migration 0030 introduces payment intents, immutable confirmed payments, append-only gateway event receipts, payment numbering and tenant/currency/channel posting profiles.

Manual payment confirmation and verified gateway confirmation both post settlement asset debit and customer-credit liability credit in one PostgreSQL transaction. Gateway signatures are delegated to provider-specific verifier adapters selected through a server-owned provider-to-tenant registry. No provider-specific live compatibility is claimed, and no provider is configured by default.

The operator API supports manual payment intake, gateway payment-intent registration, payment list/detail and a separate signed webhook endpoint. Pending, failed, cancelled, mismatched, expired or unknown-order events do not create confirmed payments or journals. Duplicate provider events and external transaction reuse are handled without duplicate posting.

Payment allocation, customer-credit application, refunds, receipts, hosted checkout creation and provider-specific live integrations remain later milestones. See `docs/PAYMENT_API_V1.md`.


## Payment Intake v1 release status (2026-12-05)
Payment Intake v1 was merged to `main` in PR #24. CI run #653 passed all three jobs, including 392 tests and Ruff. Manual and verified gateway confirmations post to settlement asset and customer-credit liability accounts. No specific live gateway provider is configured or claimed as supported; provider adapters and staging interoperability remain release gates.

## Payment Allocation and Reversal v1 release status (2026-12-05)
Payment allocation and partial reversal runtime work merged to `main` in PR #26. Migration 0031 adds immutable allocation rows and append-only reversal rows. The service locks payment then invoice, verifies tenant/subscriber/currency and computes net available credit/outstanding before posting a journal. Database triggers repeat over-allocation and over-reversal checks.

Allocation posting debits customer-credit liability and credits accounts receivable. Reversal posts the opposite compensating journal. Operator APIs expose allocation, reversal, balance and history. Refunds are implemented separately in PR #27, credit notes in PR #28 and debit notes in PR #29. The balance API includes refund, credit-note and debit-note effects. See `docs/PAYMENT_ALLOCATION_API_V1.md`.


## Refund Recording v1 release status (2026-12-05)
Refund Recording v1 merged to `main` in PR #27. Migration 0032 adds immutable tenant-scoped refund records. The operator workflow records a refund that has already been paid outside the platform; it does not initiate bank, cash, MFS or gateway transfers.

Refundable credit is derived as confirmed payment amount minus net invoice allocations and previous refunds. The payment row is locked before the balance is checked, and PostgreSQL triggers serialize refund activity against concurrent allocation and refund operations. Refund posting debits the original customer-credit liability and credits the original settlement asset, both derived from the immutable source payment journal. The allocation service and trigger also prevent refunded value from being allocated again.

The operator API requires a tenant-bound session, billing write permission, CSRF/origin checks, idempotency, a reason and an external payout reference. Refund rows are append-only and create a balanced compensating journal. Multi-operator approval, gateway refund APIs, chargebacks, credit/debit notes, receipts, tax and FX remain outside this milestone. See `docs/REFUND_API_V1.md`.

## Credit Note v1 release status (2026-12-05)
Credit Note v1 merged to `main` in PR #28. Migration 0033 adds immutable tenant-scoped credit notes and tenant/year numbering. The initial release is restricted to issued tax-free invoices and cannot exceed outstanding receivable value after net payment allocations and prior credit notes.

Credit note journals debit the original service-revenue account and credit the original accounts-receivable account, derived from the immutable invoice issue journal. The invoice row is locked and PostgreSQL repeats the outstanding-balance check in a trigger. The allocation service and database trigger subtract credit notes so later payment allocations cannot exceed adjusted receivables.

If an invoice is already paid or the amount remains allocated, the operator must reverse the relevant payment allocation first. Taxed invoices and credit notes that create customer-credit liabilities remain separate. See `docs/CREDIT_NOTE_API_V1.md`.

## Debit Note v1 release status (2026-12-05)
Debit Note v1 merged to `main` in PR #29. Migration 0034 adds immutable tenant-scoped debit notes and tenant/year numbering. Debit notes apply to issued tax-free invoices and increase the receivable.

Debit note journals debit the original accounts-receivable account and credit the original service-revenue account, derived from the immutable invoice issue journal. Invoice outstanding is calculated as invoice total plus issued debit notes minus net payment allocations and issued credit notes. Payment allocation and credit-note guards use the same adjustment-aware formula.

Debit notes can be issued against an already-paid invoice, creating new outstanding value that can be settled through the payment allocation API. Taxed invoices and tax adjustments remain separate. See `docs/DEBIT_NOTE_API_V1.md`.

## Payment and Refund Receipts v1 release status (2026-12-05)
Payment and Refund Receipts v1 merged to `main` in PR #30. Migration 0035 adds immutable tenant-scoped receipts and tenant/year numbering. One receipt can be issued for each confirmed payment and each already-recorded refund. Repeated or concurrent issue requests return the same stored receipt.

Receipt snapshots preserve source amount, currency, channel, gateway provider/external transaction ID where applicable, external reference, reason, subscriber/payer details, source event time and posted journal ID. PostgreSQL verifies the source snapshot, and receipt rows are append-only. Reprinting reads the same record; receipt issuance does not create or change a payment, refund or journal.

PDF generation, email/SMS delivery and tax/fiscal receipt compliance remain separate. See `docs/RECEIPT_API_V1.md`.

## Bank Statement Reconciliation v1 implementation status (2026-12-07)
Bank Statement Reconciliation v1 merged to `main` in PR #31. Migration 0036 adds immutable tenant-scoped statement batches/lines, exact payment/refund matching and append-only match history. The canonical CSV importer is bounded and idempotent; closed batches are immutable. Bank-specific formats, fees, suspense entries, partial matching, FX and full opening/closing balance validation remain separate milestones.

## Accounting Reports v1 implementation status (2026-12-07)
Accounting Reports v1 merged to `main` in PR #34. It provides read-only tenant-scoped trial balance, general ledger account activity and income statement reports over posted/reversed journal history. Reports use tenant-local date boundaries, preserve linked reversal effects and keep currencies separate. See `docs/ACCOUNTING_REPORTS_API_V1.md`.

## Accounting Configuration v1 implementation status (2026-12-07)
Accounting Configuration v1 merged to `main` in PR #35. Tenant-scoped chart-of-accounts and invoice/payment posting-profile APIs validate account ownership, type, currency and active state. Account identity/type/currency remain immutable through the API; changes are audited and protected by billing RBAC, CSRF and origin controls. See `docs/ACCOUNTING_CONFIGURATION_API_V1.md`.

## Balance Sheet Report v1 implementation status (2026-12-07)
Balance Sheet Report v1 merged to `main` in PR #36. The read-only tenant-local as-of report groups assets, liabilities and equity by currency and derives unclosed accumulated earnings from cumulative posted/reversed revenue and expense balances. It preserves reversal history and performs no FX conversion. Fiscal-period close controls merged in PR #37; optional per-currency closing journals and retained-earnings transfer merged in PR #39. See `docs/BALANCE_SHEET_REPORT_API_V1.md`.

## Fiscal Period Close and Trial Balance v1 implementation status (2026-12-07)
Fiscal Period Close and Trial Balance v1 merged to `main` in PR #37. Migration 0037 adds immutable tenant-scoped period closures and per-account/currency snapshots. Only completed non-overlapping tenant-local periods can close; draft journals and open overlapping statement batches block close. Database locks serialize close against journal and statement writes, and new journals cannot enter closed periods. Linked reversals remain allowed only in an open period. PR #39 adds an opt-in closing-journal extension that posts the entries before snapshot capture. See `docs/FISCAL_PERIOD_API_V1.md`.

## Accounting reporting and period-close implementation status (2026-12-07)
Read-only trial balance, general ledger and income statement reports are merged in PR #34. The tenant-scoped as-of balance sheet is merged in PR #36 and reports assets, liabilities and equity by currency, including unclosed accumulated earnings derived from posted/reversed revenue and expense history. Fiscal Period Close v1 is merged in PR #37 with immutable closure records, period-end trial-balance snapshots, tenant-local completed-period validation and database-enforced journal/statement-batch close controls. These reports are management controls, not jurisdiction-specific statutory statements. Optional closing journals and retained-earnings roll-forward merged in PR #39. Cash Flow Statement v1 merged in PR #41; tax/VAT and FX remain separate milestones.


## Fiscal Period Closing Entries v1 (merged PR #39, CI run #997 green)
Migration 0038 adds per-currency retained-earnings profiles and append-only closing-entry records. When explicitly requested during period close, posted revenue and expense balances are zeroed into the configured equity account before the immutable trial-balance snapshot is captured. Income-statement reports exclude closing journals and their linked reversals, while general ledger and trial balance retain them for audit. The option is disabled by default, and a closed period cannot be retroactively converted. See `docs/FISCAL_PERIOD_API_V1.md`.


## Cash Flow Statement v1 release status (merged PR #41)
Migration 0039 adds effective-dated tenant-scoped account classifications: cash equivalent, operating, investing and financing. Cash-equivalent designation is restricted to asset accounts and cannot be changed after assignment. Non-cash classifications can be updated prospectively; prior effective intervals remain in history with operator attribution and a reason.

The direct-method cash-flow report is read-only and separates currencies. It includes posted/reversed journal activity, excludes transfers between configured cash-equivalent accounts, and reconciles opening cash plus net movement to the ledger closing balance. Unclassified movements remain visible and can make classification incomplete without breaking the cash reconciliation. No FX conversion is performed. See `docs/CASH_FLOW_STATEMENT_API_V1.md`. CI passed 471 tests, Ruff, FreeRADIUS REST/PAP integration and Ubuntu 24.04 package validation.


## Accounts Receivable Aging Report v1 implementation status (under review)
The report calculates issued-invoice receivables as of a tenant-local date. Outstanding balances include debit notes and subtract credit notes and net payment allocations; allocation reversals restore receivables. Events created or issued after the report cutoff are excluded, preserving historical as-of balances. Results are separated by currency and grouped into current, 1-30, 31-60, 61-90 and 91+ days overdue. No FX conversion or collection actions are performed. See `docs/AR_AGING_REPORT_API_V1.md`.
