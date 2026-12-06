# Fiscal Period Close and Trial Balance API v1

Status: merged to `main` in PR #37. CI run #977 passed all three required jobs.

## Period semantics

- Period boundaries are inclusive ISO dates interpreted in the tenant's configured IANA timezone.
- Only completed periods can be closed. The period end must be before the tenant's current local date.
- Closed ranges cannot overlap. Choose a consistent close granularity, such as monthly or annual, for a tenant. A monthly-closed range cannot later be wrapped in an overlapping annual close.
- A close is permanent in v1. There is no reopen endpoint. Corrections are posted as new journals in an open period.

## Close controls

`POST /operator/finance/fiscal-periods/close`

Request body:

```json
{
  "period_start": "2026-11-01",
  "period_end": "2026-11-30",
  "reason": "Completed monthly accounting close"
}
```

The close is rejected when:
- The date range overlaps an existing closed period.
- A draft journal has an effective date inside the period.
- An imported bank statement batch overlapping the period remains open.
- The tenant timezone is invalid or the period is current/future.

The database serializes close against journal creation/posting and statement-batch import/close using tenant row locks. After close, new journals or changes that would place a journal in the closed date range are rejected at the database boundary.

A reversal of a journal from a closed period is still possible when the new, linked reversal journal is effective in an open period. The original posted journal may transition to reversed, but its original effective date and lines remain immutable.

## Trial balance

- `GET /operator/finance/reports/trial-balance?as_of=YYYY-MM-DD`: live trial balance as of a tenant-local date.
- `GET /operator/finance/fiscal-periods/closures`: paginated closure history.
- `GET /operator/finance/fiscal-periods/closures/{closure_id}`: closure metadata.
- `GET /operator/finance/fiscal-periods/closures/{closure_id}/trial-balance`: immutable period-end snapshot.

The snapshot is cumulative through the inclusive period end and includes every chart-of-accounts account, account code/name/type snapshots, currency, cumulative debit/credit totals and debit/credit balances. Trial-balance totals are checked independently per currency. Reversed original journals remain included with their linked reversal journals, so the net effect is preserved.

Mutations require billing write permission, origin validation, CSRF and audit logging. Reads require billing read permission. Tenant identity and operator identity come from the authenticated session.

## Deliberate exclusions

- No reopening, backdated adjustment or automatic closing journal.
- No revenue/expense closing into retained earnings.
- No cash-flow, AR aging or tax/VAT report in this milestone. Income statement and balance sheet reports are available separately; see `docs/ACCOUNTING_REPORTS_API_V1.md` and `docs/BALANCE_SHEET_REPORT_API_V1.md`.
- No FX translation or cross-currency aggregation.
- No jurisdiction-specific fiscal/tax compliance claim.

The live and closed trial balance is the accounting control report in v1. Full management and statutory reports remain a separate milestone.
