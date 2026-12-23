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
