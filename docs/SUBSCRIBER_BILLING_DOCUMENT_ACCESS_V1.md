# Subscriber Billing Document Access V1

Status: subscriber OTP identity/session APIs and tenant/subscriber-scoped invoice and receipt read APIs are implemented behind a dedicated subscriber web-session dependency. The separate customer frontend foundation is now implemented under `/portal`, including OTP sign-in, session validation, account overview, invoice listing, receipt listing, and private PDF links. Production exposure remains gated on full integration, browser, and security validation.

## Objective

Allow a subscriber to securely view and download their own issued invoices and payment/refund receipts without exposing operator-only endpoints, tenant identifiers, or reusable public document URLs.

## Current boundary

- Invoice detail/PDF and receipt detail/PDF routes are authenticated operator APIs.
- They require operator permissions and derive tenant scope from the authenticated operator principal.
- RADIUS PAP credentials authenticate network access. They are not browser login credentials and must never be reused as a subscriber portal password or session.
- Subscriber contact verification exists as a separate workflow, but a verified email address alone is not an authenticated web session.
- No customer-facing route may call an operator endpoint with an operator session, accept a browser-supplied tenant ID, or expose a document through a permanent bearer URL.

## Required subscriber identity boundary

Subscriber identity and session primitives are now implemented. Preserve the following boundary in all frontend and future API work:

1. A subscriber web identity is explicitly enrolled and linked to exactly one subscriber and tenant. Do not implicitly enable portal access merely because a RADIUS subscriber exists. The OTP challenge, verification, session lookup, and logout APIs are implemented.
2. Enrollment and recovery require a verified contact channel and an auditable proof-of-control challenge. A verified contact profile is a prerequisite, not a session.
3. Use a separate passwordless OTP or passkey authentication flow. Do not accept PAP/CHAP credentials, cleartext RADIUS passwords, or password hashes as portal authentication material.
4. Store only a hash of one-time challenges. Challenges must be short-lived, single-use, purpose-bound, attempt-limited, and invalidated after successful use.
5. Subscriber sessions use opaque, high-entropy, server-side session identifiers in Secure, HttpOnly, SameSite cookies. Apply CSRF protection to state-changing requests, origin validation, session rotation, idle/absolute expiry, and revocation.
6. Derive tenant and subscriber IDs exclusively from the authenticated subscriber session. Never trust IDs in query parameters, request bodies, or document URLs for authorization.
7. Keep operator sessions and subscriber sessions cryptographically and operationally separate.

## Document API contract

Implemented read-only endpoints:

- `GET /subscriber-portal/session`: verify the current subscriber web session.
- `POST /subscriber-portal/login/challenge`: request a challenge for an enrolled identity, with indistinguishable responses to avoid account enumeration.
- `POST /subscriber-portal/login/verify`: consume the challenge and create a subscriber web session.
- `POST /subscriber-portal/logout`: revoke the current subscriber session.
- `GET /subscriber-portal/invoices`: list only this subscriber's issued/void invoices with bounded pagination.
- `GET /subscriber-portal/invoices/{invoice_id}`: read the immutable invoice snapshot after tenant and subscriber binding.
- `GET /subscriber-portal/invoices/{invoice_id}/pdf`: render the same immutable invoice snapshot as a no-store PDF.
- `GET /subscriber-portal/receipts`: list this subscriber's payment/refund receipts with bounded pagination.
- `GET /subscriber-portal/receipts/{receipt_id}`: read the immutable receipt snapshot after tenant and subscriber binding.
- `GET /subscriber-portal/receipts/{receipt_id}/pdf`: render the same immutable receipt snapshot as a no-store PDF.

Draft invoices must never be visible to subscribers. Voided invoices remain visible with their void status and recorded metadata. Receipts are visible only after they have been issued for a confirmed payment or recorded refund.

## Authorization and privacy invariants

- Every repository query must bind both `tenant_id` and `subscriber_id` from the authenticated session, including the final PDF lookup.
- Cross-subscriber and cross-tenant identifiers return the same not-found response.
- Use `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, safe content disposition, and no third-party analytics on document routes.
- PDF attachment filenames use the opaque document UUID, not invoice/receipt numbers or other snapshot text, so database values cannot influence response header syntax.
- Do not put document IDs, OTPs, session tokens, or contact details in analytics, referrers, logs, or public URLs.
- Do not email attachments or permanent public links. Initial delivery should be a notification that asks the subscriber to sign in to the portal.
- Record security audit events for enrollment, challenge delivery, successful/failed login, session revocation, and document access. Do not log challenge values or document contents.
- Document access is read-only. It must not issue invoices/receipts, change balances, allocate payments, refund money, or mutate journals.

## Document-access audit metadata

Document list, detail, and PDF requests write append-only audit events in the same database transaction as the authorized lookup. The JSONB metadata contract is deliberately narrow:

- Invoice/receipt list events: `outcome: returned` and a non-negative integer `result_count`.
- Invoice/receipt detail and PDF events: `outcome: returned` or `not_found`.
- No document identifiers, document contents, contact details, or caller-supplied arbitrary metadata are accepted in this field.
- The persistence layer validates the action-specific metadata shape before issuing the INSERT. Boolean values are not accepted as result counts.
- Request correlation IDs are optional and accepted only as 1–128 ASCII letters, digits, periods, underscores, colons, or hyphens. Malformed client-supplied `X-Request-ID` values are omitted from the audit event.
- Remote IP values are accepted only when they parse as unscoped IPv4 or IPv6 addresses and are normalized before persistence. Missing, scoped, or non-IP ASGI client values are stored as `NULL`; forwarded headers are not trusted by this audit path.
- User-Agent values are treated as untrusted header data. The persistence layer replaces non-printable and non-ASCII characters with spaces, trims the result, limits it to 512 characters, and stores an empty result as `NULL`. Non-string values are rejected before the INSERT.

Successful subscriber login writes the canonical direct-peer IP and sanitized User-Agent to both the session record and the login audit event. The persistence boundary independently validates IP values as unscoped IPv4 or IPv6, normalizes them, and rejects invalid values before either INSERT. It never derives the address from forwarding headers. User-Agent values receive the same printable-ASCII filtering and 512-character limit used by document-access audit records.

Missing and cross-subscriber records use the same not-found response and audit outcome, avoiding disclosure of whether a document exists for another subscriber.

## Delivery sequence

1. Identity, challenge, encrypted delivery, session, CSRF, origin, rate-limit and revocation primitives are implemented with migrations and focused tests.
2. Tenant/subscriber-bound document repositories and APIs are implemented. Their SQL scopes every document query by both authenticated tenant and subscriber IDs, hides drafts and cross-subscriber records, and records document access audit events. API and PostgreSQL integration coverage remains a release gate.
3. A separate subscriber-facing frontend shell and OTP sign-in flow are implemented under `frontend/src/app/portal`; they use a dedicated subscriber API client and never reuse the operator layout or API client.
4. Mobile-first invoice and receipt lists, detail views, pagination, and authenticated PDF links are implemented. Backend regression tests cover invoice/receipt detail payloads, subscriber/tenant scoping, and pagination bounds.
5. Browser-level verification of OTP login, session persistence/revocation, invoice and receipt navigation, and PDF downloads remains outstanding. Complete HTTPS staging tests, session fixation/CSRF and rate-limit validation, and penetration review before enabling in production.

## Release gates

- No unauthenticated or long-lived bearer document links.
- No reuse of RADIUS credentials or operator cookies.
- No client-supplied tenant/subscriber authorization.
- No production exposure until all session, challenge, authorization, audit and isolation tests pass in CI and staging.
- Email/SMS delivery remains disabled until a verified provider, sender identity, consent policy, retry policy and dead-letter operations are configured.
- This feature does not make claims about statutory tax/fiscal compliance.


## Subscriber portal document detail UI

The subscriber-facing portal now includes invoice and receipt detail routes:

- `/portal/invoices/[invoiceId]` loads the authenticated subscriber-scoped invoice detail, including line items, service period, subtotal, discounts, tax, total, and void status/reason.
- `/portal/receipts/[receiptId]` loads the authenticated subscriber-scoped receipt detail, including payment channel/provider, payer snapshot, source reference, transaction ID, and payment/issue dates.
- Both detail views link to the corresponding private PDF endpoint. Detail navigation is linked from the paginated document lists.
- Invoice and receipt lists use backend `total`, `limit`, and `offset` values for pagination. The dashboard uses backend totals rather than only the first page's item count.

The frontend uses the existing document detail APIs. Tenant and subscriber scope continue to come from the authenticated server-side portal session. Browser-level verification of the complete OTP/session/PDF flow remains a release gate.
