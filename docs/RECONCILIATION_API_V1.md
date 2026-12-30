# Bank Statement Reconciliation API v1

Status: merged to `main` in PR #31. CI run #47526801823 passed all three required jobs.

## Scope

Reconciliation v1 imports a canonical, single-currency CSV statement for a tenant-owned active asset account, matches statement credits to posted payments and statement debits to posted refunds, records immutable match history, and closes a batch only when every imported line is matched.

It does not post money or create journal entries. The existing payment/refund journals remain the accounting source of truth.

## Canonical CSV format

The upload must be UTF-8 CSV with this exact header order:

```csv
transaction_date,direction,amount,currency,reference,external_transaction_id,description
```

Rules:
- `transaction_date`: ISO date `YYYY-MM-DD`.
- `direction`: `credit` for money entering the settlement account, `debit` for money leaving it.
- `amount`: positive decimal, maximum four fractional digits. Amounts are never parsed through binary floating point.
- `currency`: three uppercase letters. One batch supports one currency.
- At least one of `reference` or `external_transaction_id` is required.
- `description` is optional.
- Maximum upload: 5 MiB and 10,000 rows.

Raw CSV bytes are not persisted. The system stores the file SHA-256 digest, safe filename, normalized rows and totals. Reimporting the same bytes for the same tenant/account returns the existing batch.

## Import and review endpoints

- `POST /operator/reconciliation/accounts/{account_id}/statements/import`: raw CSV body, `Content-Type: text/csv`, `X-Filename`, operator CSRF token.
- `GET /operator/reconciliation/statements/{batch_id}`: batch metadata and import totals.
- `GET /operator/reconciliation/statements/{batch_id}/lines?limit=100&offset=0`: normalized rows and active matches.
- `GET /operator/reconciliation/statements/{batch_id}/report`: line counts, credit/debit totals, matched totals and unmatched totals.
- `GET /operator/reconciliation/statements/{batch_id}/match-events?limit=100&offset=0`: append-only match/unmatch history.

## Matching

- `POST /operator/reconciliation/statements/{batch_id}/auto-match`: exact matching only.
- `POST /operator/reconciliation/statements/{batch_id}/lines/{line_id}/match`: reviewed manual match.
- `POST /operator/reconciliation/statements/{batch_id}/lines/{line_id}/unmatch`: reverse an active match with a reason.

Automatic matching requires exact source reference or external transaction ID, amount, currency, direction and settlement account. Incoming statement credits match the debit settlement line in a posted payment journal. Outgoing statement debits match the credit settlement line in a posted refund journal. Ambiguous and unmatched lines remain visible for operator review.

Manual matching may accept a reference discrepancy, but still requires exact amount, currency, direction and settlement account. The operator must provide a reason. PostgreSQL independently verifies the source payment/refund and journal before accepting either match type.

A payment or refund can be actively matched to only one statement line across the tenant. A statement line can have only one active match. Unmatching preserves the previous match row and appends an immutable event; the line or source can then be matched again while the batch remains open.

## Close a batch

`POST /operator/reconciliation/statements/{batch_id}/close`

A batch can be reconciled only when:
- Imported line count, totals and date range match the immutable statement lines.
- Every statement line has an active match.
- The batch is still open.

After close, batch metadata, statement lines and matches cannot be changed or unmatched. Reconciliation events remain append-only.

## Integrity and security

- Tenant and operator are derived from the authenticated session.
- Mutations require billing write permission, origin validation, CSRF and audit logging. Reads require billing read permission.
- The settlement account must be an active asset account in the statement currency.
- Payment/refund matches must point to posted journals and the exact settlement account.
- PostgreSQL locks the batch and line during match changes and serializes line import against batch close.
- File import is idempotent by tenant, account and file digest.
- Match/unmatch events are append-only. Imported statement lines are append-only.
- No bank credentials, account login secrets, raw statement files or provider credentials are stored.

## Deliberate exclusions

- Bank-specific CSV layouts, OFX, MT940, CAMT, direct bank APIs and scheduled imports.
- Bank fees, chargebacks, interest, deposits without a payment record, suspense entries and manual journal adjustments.
- Partial line splitting, one-to-many matching and many-to-one matching.
- Fuzzy/date-window matching. Automatic matching uses exact identifiers and amount/account controls only.
- Multi-currency conversion, FX gain/loss and opening/closing balance validation.
- Tax/fiscal reporting and financial statement generation.

Unmatched lines block batch close in v1. These exclusions are separate workflows and must not be silently forced into a payment/refund match.

## Production scale gate

The v1 import limit is 10,000 rows per batch. Before production rollout for large ISP tenants, benchmark import, exact auto-match, report and close against representative PostgreSQL data, and add chunked/bulk processing for statement periods that exceed this bound. The current row-by-row matching path is not a claim of 100,000-line statement throughput.


## Batch inventory endpoint

- `GET /operator/reconciliation/statements?limit=50&offset=0`: lists recent imported statement batches for the authenticated tenant, ordered by import time descending.
- `limit` is bounded to 1–100; `offset` is bounded to 0–1,000,000.
- Returns batch ID, settlement account ID, safe source filename, currency, statement period, line count, credit/debit totals, status and import/reconciliation timestamps.
- Requires `billing:read`. Tenant scope is always derived from the authenticated operator session. Raw CSV bytes and file digests are not included in the inventory response.
