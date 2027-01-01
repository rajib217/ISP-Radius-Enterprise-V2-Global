# Frontend Operator General Ledger Workspace V1

## Routes and access
- General ledger: `/general-ledger`.
- Immutable journal detail: `/ledger/journals/{journal_id}`.
- Both routes require an authenticated operator session.
- Account inventory is sourced from `GET /operator/reports/accounting/trial-balance?as_of={date}`.
- Ledger activity is sourced from `GET /operator/reports/accounting/accounts/{account_id}/ledger?date_from={date}&date_to={date}&limit=100&offset=0`.
- Journal detail is sourced from `GET /operator/ledger/journals/{journal_id}`.
- PDF, CSV and XLSX exports use the matching `ledger.pdf`, `ledger.csv` and `ledger.xlsx` endpoints.
- Backend `billing:read` authorization and tenant isolation remain authoritative.

## Workspace behavior
- Lists all chart-of-accounts entries, including inactive accounts, from the server's trial-balance report.
- Supports account search by code, name, account type or currency.
- Defaults to the current tenant-local browser date range for the current month and supports custom inclusive date ranges.
- Shows the full-range opening and closing normal-side balances and the total journal-line count.
- Shows up to the first 100 chronological journal lines with effective timestamp, journal reference, description, memo, debit/credit side, amount and server-calculated running balance.
- Journal references open an authenticated, read-only detail view with immutable journal header, reversal reference, all account lines and debit/credit totals.
- Offers PDF, CSV and XLSX exports when the server-reported journal-line count is within the documented 500-line export cap.
- Cancels in-flight report reads when the selected account/date range changes or the page unmounts.

## Accounting and safety
- The browser does not calculate balances or aggregate journal lines.
- The backend report includes posted and reversed journal entries according to its documented accounting policy.
- Currency identity is preserved. Journal detail shows each line's own currency; no FX conversion is performed.
- Read-only. No journal creation, posting, reversal or chart-of-accounts mutation controls are exposed.
- The backend remains responsible for tenant scoping, `billing:read` permission and export limits.
