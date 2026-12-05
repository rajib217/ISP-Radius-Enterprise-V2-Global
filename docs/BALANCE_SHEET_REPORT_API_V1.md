# Balance Sheet Report API v1

Status: implementation in progress on `feature/balance-sheet-report-v1`.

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

This platform does not yet implement fiscal-period close or retained-earnings roll-forward. Until that milestone exists, the report derives `unclosed_accumulated_earnings` from cumulative posted/reversed journal balances:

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

This is an operational management report, not a claim of statutory balance-sheet or tax compliance. It does not implement fiscal period locks, statutory classifications, deferred tax, FX translation, consolidation, or jurisdiction-specific accounting presentation. Period close and retained-earnings automation remain separate milestones.
