# Ledger Journal Read API v1

Status: implementation on `feature/ledger-journal-read-api-v1`; pending CI and review.

## Purpose

Expose immutable posted journal history to the operator console. These endpoints are read-only. They do not create, post, reverse, edit or delete journal records.

## Endpoints

Both endpoints require an authenticated operator with `billing:read`. Tenant identity is derived exclusively from the operator session.

### List journals

`GET /operator/ledger/journals?date_from=2026-12-01&date_to=2026-12-31&status=posted&currency=BDT&reference=INV&limit=100&offset=0`

Optional filters:

- `date_from` and `date_to`: both must be supplied together; inclusive tenant-local effective-date range.
- `status`: `posted` or `reversed`. Draft journals are never exposed.
- `currency`: exact three-letter uppercase currency code.
- `reference`: case-insensitive substring search, 1-96 characters.
- `limit`: 1-500, default 100.
- `offset`: 0-1,000,000, default 0.

The response includes journal ID, reference, description, effective/created timestamps, status, reversal link, currency, debit/credit totals, line count and pagination metadata. Journals are ordered by effective time descending, then creation time and ID descending.

### Journal detail

`GET /operator/ledger/journals/{journal_id}`

Returns the posted/reversed journal header, ordered immutable lines, account ID/code/name/type, side, amount, currency and memo, plus debit/credit totals and a balance assertion. Draft journals and journals belonging to another tenant return 404.

## Accounting and security rules

- Only `posted` and `reversed` entries are visible. Drafts are excluded from both list and detail.
- All queries are tenant-scoped using the authenticated operator principal.
- Date filtering uses the tenant's configured timezone and includes the complete local end date.
- Monetary values remain Decimal and serialize as decimal strings through the API response encoder.
- A journal's lines are returned in line-number order. No cross-currency aggregation is performed.
- The API is read-only and relies on the existing database posting and immutability constraints.
- Invalid UUIDs, date ranges, statuses, currencies and pagination values are rejected.

## Deliberate exclusions

- Journal creation, posting, reversal and correction workflows.
- Draft journal inspection or mutation.
- CSV/PDF/XLSX export and scheduled delivery.
- Cross-tenant or consolidated journal views.
