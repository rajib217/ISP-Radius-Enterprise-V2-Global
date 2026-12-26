# ISP RADIUS Operator Console

Next.js App Router frontend for the ISP RADIUS Enterprise operator console.

## Stack

- React 19 and Next.js 16 App Router
- Strict TypeScript
- Tailwind CSS 4
- HeroUI v3.2.9 with React Aria accessibility and Tailwind CSS 4
- Node.js 22 or newer

## Local development

```bash
cd frontend
npm install
npm run dev
```

Quality checks:

```bash
npm run lint
npm run typecheck
npm run build
```

## UI system

HeroUI v3 is the target component system for accessible forms, actions, overlays and data interactions. Its styles are loaded after Tailwind CSS 4. The project defines its own light and dark surface tokens in the Tailwind theme layer. Use HeroUI components for interactive controls and Tailwind utilities for layout and composition.

## Operator authentication

The initial sign-in, MFA verification, protected-route session check and CSRF-protected logout UI are implemented against the backend contract in `../docs/FRONTEND_OPERATOR_AUTH_FLOW_V1.md`. Production deployment still requires the same-origin API proxy, exact Origin allowlist, secure cookies, WebAuthn RP ID and MFA/KMS configuration. First-factor provisioning and administrative factor recovery remain separate workflows.

## Current scope

The operator console and subscriber portal are separate application surfaces with separate API clients and session boundaries.

- Operator routes include the overview, sign-in/MFA, subscriber directory/detail, invoice detail, receipt detail and session monitoring workspaces. Backend permissions and operator session cookies remain authoritative.
- Subscriber routes live under `/portal`: OTP sign-in, account overview, paginated invoices and receipts, invoice/receipt details and private PDF downloads.
- The subscriber portal uses `subscriber-portal-api.ts` and the `/subscriber-portal/*` API. It must never reuse operator cookies, RADIUS credentials, or operator API endpoints.
- Subscriber tenant and subscriber scope are derived by the backend from the subscriber session. The browser must not submit trusted tenant or subscriber IDs.
- The overview still contains presentation-only metrics where explicitly marked unavailable. Do not present mock values as live billing or network data.

## Subscriber portal deployment

The subscriber portal requires a same-origin HTTPS reverse proxy for the frontend and `/subscriber-portal/*` API routes. Configure the backend's exact `SUBSCRIBER_PORTAL_ALLOWED_ORIGINS`, keep `SUBSCRIBER_PORTAL_COOKIE_SECURE=true`, provision the independent `SUBSCRIBER_PORTAL_LOGIN_PEPPER`, and configure subscriber-contact KMS access plus the existing SMTP/SMS transport. Install and enable `deploy/systemd/isp-radius-subscriber-portal-login-worker.service` only after those dependencies and database permissions are ready.

Before production exposure, verify real OTP delivery, session persistence and revocation, Origin/CSRF enforcement, rate limits, subscriber isolation, and invoice/receipt PDF downloads in an HTTPS staging environment. Passing CI is necessary but does not replace this browser-level release gate.

## Mandatory integration rules

- Backend remains authoritative for identity, tenant scope, permissions, business state and audit.
- Use same-origin HTTPS operator endpoints only.
- Never send a tenant ID from the browser.
- Never expose service credentials, database credentials, monitoring tokens or provider secrets.
- The operator session must remain an HttpOnly cookie.
- State-changing requests must follow the CSRF cookie and `X-CSRF-Token` contract.
- Do not show payment success until the backend confirms canonical verified state.
- Follow `../docs/FRONTEND_ARCHITECTURE.md`, `../docs/FRONTEND_INTEGRATION.md` and `../docs/OPERATOR_CONSOLE_SECURITY.md`.

A reproducible npm lockfile and executed lint, type-check and production build results are required before production readiness. HeroUI migration is in progress; do not remove daisyUI until the remaining screens have been converted and visually validated.
