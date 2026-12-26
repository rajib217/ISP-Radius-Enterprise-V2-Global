# Frontend Subscriber Directory V1

Status: read-only directory integrated with the tenant-scoped operator API.

- Route: `/subscribers`
- API: `GET /operator/subscribers`
- Permission: `subscribers:read`
- Search: backend case-insensitive prefix match on username/full name.
- Filters: pending, active, suspended and terminated service states.
- Pagination: backend pages of 50 with exact total and has-more flag.
- Displays identity, status, service plan, speed, price/currency and creation date.
- Contact PII, password hashes and credential material are not returned.
- No create, update, suspend, terminate, plan-change or credential-reset actions are present.
- Browser never supplies a trusted tenant ID; the API derives it from the operator session.

See [Subscriber Directory API V1](SUBSCRIBER_DIRECTORY_API_V1.md).

## Subscriber detail workspace

Selecting a subscriber name opens `/subscribers/{subscriberId}`. The read-only detail view shows the subscriber identity, assigned service plan, masked contact profile when the operator has `subscribers:contacts:read`, and newest-first subscriber-targeted audit events. The detail API enforces tenant scope and `subscribers:read`; contact data is loaded separately under its existing permission. No subscriber mutation, credential, or disconnect controls are exposed.

## Subscriber billing history workspace

The subscriber detail route also loads a separate billing timeline under `billing:read`. It displays recorded invoices, confirmed payments, refunds, allocations and allocation reversals with their timestamps, references, statuses, amounts, channels and receipt numbers when available. Billing history is read-only and paginated independently from the subscriber audit log. Operators without billing-read permission see a permission message while retaining access to other subscriber sections allowed by their role.
