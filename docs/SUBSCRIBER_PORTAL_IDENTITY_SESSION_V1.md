# Subscriber Portal Identity and Session Foundation V1

Status: database foundation added in migration 0056. Authentication APIs and customer-facing UI are not yet enabled.

## Security boundary

Subscriber browser access is independent from:
- RADIUS PAP/CHAP credentials and subscriber credential hashes.
- Operator identities, MFA factors, cookies, CSRF tokens and sessions.
- Operator invoice, payment, receipt and refund APIs.

A RADIUS subscriber does not automatically receive portal access. An identity must be explicitly enrolled and is bound to exactly one tenant and subscriber.

## Migration 0056

The migration adds:

- `subscriber_portal_identities`: one explicitly enrolled browser identity per tenant/subscriber, bound to a verified contact channel and exact contact-profile version.
- `subscriber_portal_login_challenges`: short-lived, single-use, attempt-limited login challenge records. Only a digest is stored. The challenge is bound to the identity, subscriber, tenant, channel and contact version.
- `subscriber_portal_sessions`: opaque token and CSRF token digests, tenant/subscriber/identity binding, expiry, idle tracking and revocation.
- `subscriber_portal_audit_events`: append-only security audit records with no challenge values or document content.
- Contact-profile version changes cancel pending portal challenges and revoke active portal sessions.

The migration deliberately does not create identities automatically, send OTP messages, issue sessions, or expose portal endpoints. Those behaviors require the application security layer and tests.

## Required application behavior

1. Enrollment must be an explicit operator-approved workflow and must require a verified email or phone on the current contact-profile version.
2. Challenge creation must return a generic response whether or not an identity exists. Delivery must use the verified channel and must not expose contact values or codes in API responses.
3. Challenge verification must use constant-time digest comparison, bounded attempts, expiry, single-use consumption and atomic session creation.
4. Generate independent high-entropy session and CSRF tokens. Persist only SHA-256 digests. Use Secure, HttpOnly, SameSite cookies for the session and a separate CSRF cookie/header double-submit check.
5. Resolve the session on every request and enforce identity status, subscriber status, session expiry, idle timeout and revocation.
6. Derive tenant and subscriber IDs only from the resolved session. Document repositories must bind both IDs in every query.
7. Add separate subscriber-portal rate-limit buckets. Do not reuse operator rate-limit identities or operator session middleware.
8. Audit enrollment, challenge issue/consume/failure, login, logout, revocation and document access. Never log tokens, OTPs, full contact details or document contents.

## Next implementation steps

- Add repository operations for explicit enrollment, challenge lifecycle, session creation/resolution/revocation and audit insertion.
- Add independent security primitives and FastAPI dependencies for subscriber sessions, origin checks and CSRF.
- Wire subscriber-portal rate limits independently from `/operator/*`.
- Add PostgreSQL integration and API security tests before implementing invoice/receipt document endpoints.
- Build a separate subscriber frontend and API client. Do not reuse the operator shell or API client.

## Release gate

Migration 0056 is schema only. No customer-facing access is available until repository, API, delivery, audit, isolation and browser security tests pass. Do not enable it in production based on the migration alone.
