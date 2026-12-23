# Subscriber Directory API V1

Status: read-only tenant-scoped directory endpoint implemented.

## Endpoint

`GET /operator/subscribers`

Permission: `subscribers:read`

Query parameters:
- `status`: pending, active, suspended or terminated. Optional.
- `search`: case-insensitive username/full-name prefix, maximum 128 characters.
- `limit`: 1-100, default 50.
- `offset`: 0-1,000,000, default 0.

Tenant identity is derived from the authenticated operator session. The endpoint does not accept a tenant override.

## Response

The response contains `items`, exact `total`, `limit`, `offset` and `has_more`. Each item contains subscriber ID, username, full name, service status, plan ID/code/name, price/currency, billing period, download/upload rate and creation timestamp.

## Security and query behavior

- The route requires `subscribers:read` and derives tenant identity from the authenticated server principal.
- Both count and list queries include the tenant predicate. Service-plan joins include matching tenant IDs.
- Search is prefix-based to use tenant-scoped functional indexes added in migration 0051.
- Page size and offset are bounded. Ordering is stable by creation time and ID.
- No password hash, contact PII, session details or credential material is returned.
- The endpoint is read-only. Subscriber creation, status changes, plan changes, credential resets and disconnection are separate audited workflows.

## Deployment

Apply migration 0051 before deploying the endpoint. It adds two indexes and does not modify subscriber records.
