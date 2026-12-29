# Subscriber Portal End-to-End Test Plan

Status: test plan established; automated browser execution is pending a reproducible frontend install and HTTPS staging environment.

## Scope

This plan covers the subscriber-facing Next.js routes and the separate FastAPI subscriber identity/session boundary. It does not use the operator console session or the live Right Net operator panel as a substitute for subscriber staging.

## Test layers

1. **Frontend static quality**: ESLint, strict TypeScript, production build.
2. **API integration**: OTP challenge/verify, session resolution, logout, document list/detail/PDF authorization, tenant/subscriber isolation, audit evidence.
3. **Browser E2E over HTTPS**: real cookie behavior, navigation, form states, redirects, downloads, and browser-origin enforcement.
4. **Operational acceptance**: OTP delivery worker, SMTP/SMS transport, KMS access, reverse-proxy client IP handling, and service restart/recovery.

## Browser scenarios

| ID | Scenario | Expected result |
|---|---|---|
| SP-E2E-001 | Open `/portal/login` | Login form renders; no operator session is required |
| SP-E2E-002 | Submit valid workspace and username | Generic challenge response; no account/contact enumeration |
| SP-E2E-003 | Submit invalid or expired OTP | No session is created; safe error is shown |
| SP-E2E-004 | Submit valid OTP | Subscriber session is created and browser navigates to `/portal` |
| SP-E2E-005 | Inspect session cookies | Session cookie is HttpOnly, Secure in HTTPS, SameSite constrained, and scoped to `/subscriber-portal`; CSRF cookie is readable at `/` |
| SP-E2E-006 | Open dashboard and invoice/receipt lists | Data is loaded from subscriber APIs; no mock financial data |
| SP-E2E-007 | Open an owned invoice and receipt | Correct immutable details render; PDF download uses authenticated API route |
| SP-E2E-008 | Request another subscriber's document | API returns not-found without disclosing ownership |
| SP-E2E-009 | Logout with valid CSRF cookie/header and allowed Origin | Session is revoked and both cookies are cleared with their original paths |
| SP-E2E-010 | Logout with missing/incorrect CSRF or disallowed Origin | Request is rejected; session remains protected |
| SP-E2E-011 | Expire or revoke a session, then revisit a protected route | Portal returns to login; protected data is not rendered |
| SP-E2E-012 | Exceed challenge/verify limits | Rate limit response is displayed safely; no identity enumeration |

## Required staging fixtures

- Dedicated HTTPS staging hostname routed to the PR build and staging API.
- Two test tenants and at least two subscribers in one tenant.
- Explicitly enrolled subscriber identities with verified test contacts.
- Test-only SMTP or SMS transport and KMS key permissions for the delivery worker.
- Issued invoice, void invoice, payment receipt, and refund receipt fixtures.
- A trusted reverse proxy configured to pass the real client address at the application boundary.
- Test accounts and fixture IDs that contain no production customer data.

## Release gates

- All CI jobs pass on the exact PR head.
- Browser E2E suite runs against the exact deployed PR revision over HTTPS.
- OTP delivery and expiry are observed end-to-end.
- Cookie flags and paths are inspected in the browser, not inferred from source alone.
- Cross-tenant and cross-subscriber document access is denied.
- PDF responses are authenticated, private/no-store, and correctly audited.
- Logout invalidates the server-side session and clears cookies using matching paths.
- No staging credentials, OTP values, customer contact details, or document contents appear in logs or test artifacts.

## Current limitations

The repository currently has no committed `frontend/package-lock.json` and no Playwright configuration or browser-test script. The CI workflow currently uses `npm install`, not `npm ci`. Add a lockfile and pin the browser-test toolchain before enabling deterministic browser E2E in CI.

No staging URL or subscriber test credentials have been supplied. The live operator panel is not a valid target for these tests. Until staging is available, browser execution, real OTP delivery, and live PDF authorization remain explicitly unverified.
