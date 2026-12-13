# Cash Flow Statement API v1

Status: direct-method report and account-classification APIs are implemented on `main`; bounded CSV export is under review on the current feature branch.

## Scope

A read-only direct-method cash-flow statement derived from tenant-scoped posted and reversed journal entries. The report is currency-separated and uses tenant-local inclusive date boundaries. It does not post journals, mutate account balances or convert currencies.

## Account classification

### List profile history

`GET /operator/accounting/cash-flow-account-profiles`

Requires an authenticated operator with `billing:read`. Returns current and historical classification intervals for each configured chart-of-accounts account.

### Configure or reclassify an account

`POST /operator/accounting/cash-flow-account-profiles`

Requires `billing:write`, CSRF and origin validation. Tenant identity and configured operator are derived from the authenticated session.

Request:

```json
{
  "account_id": "00000000-0000-4000-8000-000000000001",
  "classification": "operating",
  "effective_from": "2026-12-01",
  "reason": "Classify the account for direct-method cash-flow reporting"
}
```

Supported classifications:

- `cash_equivalent`: an asset account representing cash or a cash equivalent.
- `operating`: operating cash-flow counterpart activity.
- `investing`: acquisition/disposal of long-term assets and investments.
- `financing`: debt and equity financing activity.

Profile rules:

- Every profile is tenant-bound, attributed to the operator and requires a 3-500 character reason.
- Effective intervals are non-overlapping. Reclassification closes the previous interval at the new `effective_from` date; the prior classification remains in history.
- Non-cash classifications can change prospectively. The report applies the classification effective on each journal's tenant-local effective date.
- `cash_equivalent` is restricted to asset accounts and is permanent for that account. To change the cash-account set, configure a new chart account rather than reclassifying an existing cash-equivalent account.
- A cash-equivalent profile must be effective on or before `date_from` for a report. The account cannot be deactivated while cash-flow profile history references it.
- Profile history cannot be deleted. Only the current non-cash interval can be closed when a new classification is created.

## Cash-flow report

`GET /operator/reports/accounting/cash-flow-statement?date_from=2026-12-01&date_to=2026-12-31`

Requires `billing:read`. Both dates are inclusive in the tenant's configured timezone.

The response includes:

- `cash_accounts`: configured cash-equivalent accounts included in the report.
- `currency_totals`: one row per currency, never combined across currencies.
- `opening_cash`: ledger cash-equivalent balance before the local start boundary.
- `operating_cash_flow`, `investing_cash_flow`, `financing_cash_flow`: net direct-method cash movement attributed from counterpart-account classifications.
- `unclassified_cash_flow`: signed net residual cash movement that could not be attributed to one of the three activity groups.
- `unclassified_cash_movement`: gross sum of absolute unclassified residuals per journal. This prevents offsetting unclassified inflows/outflows from appearing fully classified.
- `net_change_in_cash`: net movement across all configured cash-equivalent accounts.
- `closing_cash`: opening cash plus net change.
- `ledger_closing_cash`: actual posted/reversed ledger balance through the inclusive end boundary.
- `reconciliation_difference`: calculated closing cash minus ledger closing cash.
- `is_reconciled`: true when the reconciliation difference is zero.
- `classification_complete`: true only when gross unclassified cash movement is zero.

Internal transfers between two configured cash-equivalent accounts have zero aggregate cash movement and are excluded from activity totals. Journals without cash-equivalent movement do not contribute to the direct-method statement. Reversed journals and their posted reversals retain their historical effective dates and are included according to the requested date range.

A report can be fully reconciled while `classification_complete=false`. In that case the cash balance is correct, but one or more counterpart accounts still need an operating, investing or financing classification.

## Accounting and operational constraints

- Monetary arithmetic uses PostgreSQL numeric/Decimal values; no binary floating-point totals.
- The report never sums different currencies and does not perform FX translation.
- Closing journals between revenue/expense and retained earnings do not affect cash flow because they contain no cash-equivalent account movement.
- Cash-flow account classifications are configuration metadata; they do not change journal entries or the general ledger.
- PDF/XLSX/CSV export, indirect-method reporting, budgets, forecasts, tax/VAT and consolidated FX reporting remain separate milestones.


## CSV export

`GET /operator/reports/accounting/cash-flow-statement.csv?date_from=2026-12-01&date_to=2026-12-31`

- Requires the same authenticated operator session and `billing:read` permission as the JSON report; tenant identity is derived from the session.
- Reuses the direct-method cash-flow report calculation and exports configured cash-equivalent account metadata plus one summary row per currency.
- Currency summary rows include opening cash, operating/investing/financing flows, signed and gross unclassified movement, net change, calculated and ledger closing cash, reconciliation difference, reconciliation status and classification completeness.
- Currencies are never combined and no FX conversion is performed.
- The export is capped at 500 cash-equivalent accounts. Larger reports return HTTP 422 rather than silently truncating; use the JSON endpoint for the full report.
- Uses UTF-8 CSV, safe attachment headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Untrusted account text that could be interpreted as a spreadsheet formula is escaped.
- Export is read-only and does not modify journal entries, cash-flow classifications or account balances.
