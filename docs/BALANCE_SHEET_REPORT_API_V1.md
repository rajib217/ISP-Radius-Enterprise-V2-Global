# Balance Sheet Report API v1

Status: merged to `main` in PR #36. CI run #972 passed all three required jobs.

## Endpoint

`GET /operator/reports/accounting/balance-sheet?as_of=2026-12-31`

Requires an authenticated operator with `billing:read`. Tenant identity is derived from the authenticated operator session. The date is interpreted in the tenant's configured timezone and is inclusive through the end of that local calendar day.

## Report structure

The response contains:
- Asset accounts and their debit-normal balances.
- Liability accounts and their credit-normal balances.
- Equity accounts and their credit-normal balances.
- Currency totals with assets, liabilities, posted equity accounts, unclosed accumulated earnings, total equity, total liabilities/equity and balance difference.
- A per-currency `is_balanced` flag and a top-level `is_balanced` flag.

## Accumulated earnings

Fiscal Period Close v1 is implemented in PR #37, but automatic closing journals and retained-earnings roll-forward are not. The report therefore derives `unclosed_accumulated_earnings` from cumulative posted/reversed journal balances:

`revenue credit-normal balance - expense debit-normal balance`

This is added to the posted equity-account balances. If prior-year earnings have already been closed through journal entries into a retained-earnings equity account, those entries are reflected in that account and the closed revenue/expense balances no longer contribute.

The report does not post a closing journal, change accounts, or mutate any financial history.

## Historical and currency semantics

- Draft journals are excluded.
- Posted journals and their later-reversed originals remain in historical calculations. Linked posted reversal entries are included as separate journal events.
- Every currency is calculated independently. There is no implicit FX conversion or cross-currency total.
- Monetary values are serialized as decimal strings.
- Inactive chart accounts remain included when they have historical balances.

## Limitations

This is an operational management report, not a claim of statutory balance-sheet or tax compliance. It does not implement statutory classifications, deferred tax, FX translation, consolidation, automatic closing journals, retained-earnings roll-forward or jurisdiction-specific accounting presentation. Fiscal-period close controls are implemented separately; see `docs/FISCAL_PERIOD_API_V1.md`.


## Fiscal-period closing entries
When a period is closed with `close_income_statement=true`, the configured retained-earnings account receives the net operating result for each currency. The closing journal is included in the immutable period-end trial-balance snapshot. The balance sheet then reports zero unclosed accumulated earnings for that closed period while showing the amount in equity. If the close option is not enabled, the existing cumulative unclosed-earnings calculation remains in effect. See `docs/FISCAL_PERIOD_API_V1.md`.


## CSV export

`GET /operator/reports/accounting/balance-sheet.csv?as_of=2026-12-31`

## PDF export

`GET /operator/reports/accounting/balance-sheet.pdf?as_of=2026-12-31`

- Produces an A4 landscape PDF with currency-separated balance summaries and account detail grouped into assets, liabilities and equity.
- Displays debit/credit totals, normal balances, inactive status, unclosed accumulated earnings and per-currency balance differences.
- Uses the same tenant-local as-of report service and authenticated `billing:read` permission as the JSON endpoint.
- The export is capped at 500 account rows. Larger reports return HTTP 422 rather than silently truncating; use the JSON endpoint for the complete report.
- Responses use an attachment filename, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`.
- The PDF is a read-only management report, not a claim of statutory or tax compliance.

- Requires the same authenticated operator session and `billing:read` permission; tenant identity is derived from the session.
- Exports asset, liability and equity account rows, followed by one summary row per currency containing assets, liabilities, posted equity, unclosed accumulated earnings, total equity, total liabilities/equity and balance difference.
- Currency summaries remain separate. No FX conversion or cross-currency aggregation is performed.
- The export is capped at 500 account rows. Larger reports return HTTP 422 rather than silently truncating; use the JSON endpoint for the complete report.
- Uses UTF-8 CSV, safe attachment headers, `Cache-Control: no-store` and `X-Content-Type-Options: nosniff`. Untrusted text that could be interpreted as spreadsheet formulas is escaped.
- Export is read-only and does not post journals or modify account balances.


## XLSX export

`GET /operator/reports/accounting/balance-sheet.xlsx?as_of=2026-12-31`

- Produces Report Info, Assets, Liabilities, Equity and Currency Summary worksheets.
- Account worksheets include account code/name, currency, active status, debit/credit totals and normal balance.
- Currency Summary includes assets, liabilities, posted equity accounts, unclosed accumulated earnings, total equity, total liabilities/equity, balance difference and per-currency balanced status.
- Monetary values are numeric Excel cells with four-decimal display precision. Formula-leading untrusted text is stored as literal text.
- The export is capped at 500 account rows and returns HTTP 422 rather than silently truncating. Uses safe XLSX attachment, no-store and nosniff headers.
- Read-only management report. No FX conversion or statutory/tax compliance claim.
