# Subscriber Portal Identity and Session Foundation V1

Status: migrations 0056/0057, subscriber OTP authentication/session APIs, encrypted OTP delivery worker, reusable authenticated-session dependency, tenant/subscriber-bound invoice and receipt detail/list/PDF APIs, and the separate `/portal` frontend are implemented. Production rollout remains gated on HTTPS staging verification and security review.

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

The migration deliberately does not create identities automatically or enable customer billing-document access. Challenge delivery and session issuance are implemented by separate application components and remain subject to their own deployment configuration and tests.

## Application foundation added

- `src/isp_radius/security/subscriber_portal_auth.py` creates independent high-entropy session/CSRF tokens, stores only SHA-256 digests, creates five-minute challenge expiry windows, and HMAC-peppers eight-digit OTP digests bound to tenant, subscriber, identity, challenge and contact version.
- `src/isp_radius/persistence/subscriber_portal_repository.py` implements explicit enrollment against a verified current contact version, identity lookup, challenge creation and one-time consumption with a five-attempt lockout, session creation/resolution and revocation.
- Session resolution rechecks the identity, current contact-profile version and verified channel. Contact changes revoke sessions/challenges through the database trigger. Rebinding an identity requires the new contact version to be verified first.
- Focused cryptographic tests are in `tests/test_subscriber_portal_auth.py`.

These components provide OTP challenge and verification endpoints plus encrypted delivery. The public API is mounted at `POST /subscriber-portal/login/challenge`, `POST /subscriber-portal/login/verify`, `GET /subscriber-portal/session` and `POST /subscriber-portal/logout`. Challenge responses are generic for eligible and ineligible usernames; the API applies a separate IP rate-limit bucket and the repository enforces a per-identity issuance limit. Verification sets separate cookies: the session token is Secure, HttpOnly, SameSite=Strict and scoped to `/subscriber-portal`; the CSRF token is Secure, JavaScript-readable, SameSite=Strict and scoped to `/` so pages under `/portal` can read it and echo it in `X-CSRF-Token`. Logout requires Origin validation and double-submit CSRF validation, revokes the session and clears each cookie using its original path. The reusable authenticated-session dependency and customer invoice/receipt list, detail and PDF routes are implemented and mounted separately from operator APIs.

## Required application behavior

1. Enrollment must be an explicit operator-approved workflow and must require a verified email or phone on the current contact-profile version.
2. Challenge creation must return a generic response whether or not an identity exists. Delivery must use the verified channel and must not expose contact values or codes in API responses.
3. Challenge verification must use constant-time digest comparison, bounded attempts, expiry, single-use consumption and atomic session creation.
4. Generate independent high-entropy session and CSRF tokens. Persist only SHA-256 digests. Use a Secure, HttpOnly, SameSite=Strict session cookie scoped to `/subscriber-portal`; use a separate Secure, JavaScript-readable, SameSite=Strict CSRF cookie scoped to `/` for the `/portal` UI's double-submit header. Clear each cookie using its original path.
5. Resolve the session on every request and enforce identity status, subscriber status, session expiry, idle timeout and revocation.
6. Derive tenant and subscriber IDs only from the resolved session. Document repositories must bind both IDs in every query.
7. Add separate subscriber-portal rate-limit buckets. Do not reuse operator rate-limit identities or operator session middleware.
8. Audit enrollment, challenge issue/consume/failure, login, logout, revocation and document access. Never log tokens, OTPs, full contact details or document contents.

## Implemented application and frontend scope

- Explicit identity enrollment, challenge lifecycle, server-side sessions, revocation, audit events, Origin checks, CSRF validation and independent subscriber-portal rate limits are implemented.
- Tenant/subscriber-scoped invoice and receipt list, detail and PDF endpoints are implemented. Draft invoices are excluded and cross-subscriber document lookups are not disclosed.
- The separate `/portal` frontend provides OTP sign-in, account overview, paginated invoice and receipt lists, detail views and authenticated PDF links. It uses a dedicated API client and does not reuse the operator session or API client.
- CI currently covers backend tests, Ruff, frontend lint/type-check/build, Ubuntu 24.04 FreeRADIUS packages and FreeRADIUS REST integration. Browser-level verification against HTTPS staging remains outstanding.

## Release gate

The implementation is present, but production exposure still requires HTTPS staging validation of real OTP delivery, Secure/HttpOnly cookie behavior, Origin and CSRF enforcement, rate limits, session expiry/revocation, cross-tenant and cross-subscriber isolation, and invoice/receipt PDF authorization. Do not treat passing CI unit/integration checks as a substitute for this browser and deployment verification.


## Migration 0057: encrypted login delivery queue

The login challenge table now carries a KMS-envelope-encrypted OTP payload and a separate durable delivery state. The encrypted payload uses the existing subscriber-contact verification encryption primitive, bound to the exact tenant, subscriber, challenge, channel and contact version. The plaintext OTP is not persisted.

Delivery queue operations in `subscriber_portal_repository.py` now:
- Lease eligible email/phone challenges with `FOR UPDATE SKIP LOCKED`.
- Fence delivery acknowledgements with per-lease UUID tokens.
- Bound batches, lease duration, retry delay and delivery attempts.
- Reclaim expired processing leases and move exhausted deliveries to a dead-letter state.
- Require delivery state `delivered` before challenge consumption can create a subscriber browser session.

The database guard makes challenge evidence immutable and prevents terminal delivery states from being reopened. The public challenge/verify API and dedicated delivery worker are implemented separately. The dedicated `isp-radius-subscriber-portal-login-worker` reuses the established SMTP/SMS transport, encrypted contact-profile lookup and KMS decryption. Its systemd unit is `deploy/systemd/isp-radius-subscriber-portal-login-worker.service`; it reads the same protected `/etc/isp-radius/worker.env` transport/KMS settings as contact verification. It logs challenge identifiers and bounded error codes only, never OTPs, destinations or provider payloads. Delivery remains at-least-once, so a provider may receive a duplicate of the same short-lived code after a crash.


### Worker operations

Install the package entry point and systemd unit, then enable the worker only after the shared contact-verification SMTP/SMS transport, KMS permissions and database grants are configured. The worker polls only portal login challenges and does not consume operator notifications or contact-verification challenges. It uses fenced delivery leases and marks expired, superseded or exhausted challenges as non-deliverable.


## Subscriber portal login configuration

Configure these values before enabling the login API:

- `SUBSCRIBER_PORTAL_LOGIN_PEPPER`: independent random secret with at least 32 bytes. Keep it separate from operator MFA, contact verification and payment secrets.
- `SUBSCRIBER_PORTAL_ALLOWED_ORIGINS`: comma-separated exact HTTPS origins allowed to initiate portal login requests.
- `SUBSCRIBER_PORTAL_COOKIE_SECURE=true`: keep enabled in staging and production. It may be disabled only in local development/test.
- `SUBSCRIBER_CONTACT_KMS_KEY_ID`, AWS region and least-privilege KMS permissions: the portal uses the existing subscriber-contact envelope encryption context and worker decryption provider.
- SMTP and/or SMS transport settings in `/etc/isp-radius/worker.env`, shared with the subscriber contact-verification worker.

The API uses a separate IP rate-limit namespace from operator traffic: 10 challenge/verify requests per five-minute window per source IP. The repository additionally limits each identity to five challenge issues per hour. Deploy behind a trusted reverse proxy that preserves the actual client address at the application connection boundary; forwarded headers are not trusted implicitly.

## Current login API release boundary

The login, session inspection and logout endpoints are implemented, but the subscriber portal is not yet a complete customer product. Invoice and receipt read routes are now mounted behind the reusable subscriber-session dependency. They are read-only, tenant/subscriber-bound and audit document access. Do not expose these routes in production until PostgreSQL integration, cross-tenant/cross-subscriber isolation, PDF authorization, browser cookie, HTTPS, rate-limit and security tests pass. Future authenticated write routes must enforce CSRF and Origin validation.
