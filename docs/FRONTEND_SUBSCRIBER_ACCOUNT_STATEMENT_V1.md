# Frontend Subscriber Account Statement Workspace V1

Status: implemented as a read-only operator workspace under each subscriber.

- Route: `/subscribers/{subscriber_id}/statement`
- Permission: `billing:read`
- JSON API: `GET /operator/reports/billing/subscribers/{subscriber_id}/account-statement`
- PDF API: `GET /operator/reports/billing/subscribers/{subscriber_id}/account-statement/pdf`
- Date range uses inclusive tenant-local calendar dates and the tenant's configured IANA timezone.
- Opening, debit, credit and closing balances are shown independently for every currency. No foreign-exchange conversion or cross-currency summation is performed.
- Transaction rows preserve historical event timestamps and currency-specific running balances. Pagination is bounded to 100 rows per request and uses the API's complete-period running balances.
- PDF export uses the existing 500-transaction complete-statement limit. The UI displays the backend's explicit limit error rather than silently exporting a partial document.
- The workspace is read-only and does not create allocations, adjustments, refunds or journal entries.

The subscriber detail workspace links to this statement route. Operator authentication and tenant scope remain backend-enforced. The subscriber-facing portal is intentionally not wired to this operator-only endpoint.
