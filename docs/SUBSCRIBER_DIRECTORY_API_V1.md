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

## Subscriber detail

`GET /operator/subscribers/{subscriber_id}?event_limit=20&event_offset=0` returns a read-only detail resource for the authenticated tenant. The API derives tenant identity from the operator session, validates the subscriber UUID, joins the service plan on both tenant ID and plan ID, and returns 404 when the subscriber is absent from that tenant.

The response includes basic subscriber identity and status, assigned plan metadata, and a bounded newest-first audit event page. Audit history is restricted to `operator_audit_events` rows whose tenant, target type, and target ID match the authenticated tenant and requested subscriber. Only action, actor kind, operator email, timestamp, and allow-listed contact-verification metadata are exposed. Contact contents, encrypted payloads, credentials, password hashes, and arbitrary audit metadata are never returned.

Audit pagination accepts 1–50 events and offsets up to 100,000. The route requires `subscribers:read`. Contact profile data remains a separate endpoint protected by `subscribers:contacts:read` and returns masked values only.

## Subscriber billing history

`GET /operator/subscribers/{subscriber_id}/billing-history?limit=50&offset=0` requires `billing:read` and derives tenant identity exclusively from the authenticated operator session. It returns a bounded, newest-first timeline of invoice, credit note, debit note, confirmed payment, refund, payment allocation, and allocation reversal records. Every branch is constrained to the same tenant and subscriber through the owning payment/invoice relationships. The response contains reference identifiers, status, timestamp, amount/currency, payment channel, safe reason/reference text and receipt number where available. It does not expose gateway credentials, raw provider payloads, customer contact data, journal internals, or arbitrary metadata.

Pagination accepts 1–100 events and offsets up to 1,000,000. Missing or cross-tenant subscribers return 404. The API is read-only and does not create invoices, record payments, allocate credit, issue receipts, or perform refunds.
