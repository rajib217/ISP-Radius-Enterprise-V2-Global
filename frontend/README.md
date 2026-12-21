# ISP RADIUS Operator Console

Next.js App Router frontend for the ISP RADIUS Enterprise operator console.

## Stack

- React 19 and Next.js 16 App Router
- Strict TypeScript
- Tailwind CSS 4
- HeroUI v3.2.9 with React Aria accessibility and Tailwind CSS 4
- daisyUI 5.8.3 retained temporarily while existing screens migrate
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

HeroUI v3 is the target component system for accessible forms, actions, overlays and data interactions. Its styles are loaded after Tailwind CSS 4. Existing screens still use daisyUI classes during the staged migration, so daisyUI remains installed temporarily to avoid visual regressions. Do not introduce new daisyUI-specific UI. Migrate existing components to HeroUI and remove daisyUI only after no daisyUI classes or theme tokens remain.

## Operator authentication

The initial sign-in, MFA verification, protected-route session check and CSRF-protected logout UI are implemented against the backend contract in `../docs/FRONTEND_OPERATOR_AUTH_FLOW_V1.md`. Production deployment still requires the same-origin API proxy, exact Origin allowlist, secure cookies, WebAuthn RP ID and MFA/KMS configuration. First-factor provisioning and administrative factor recovery remain separate workflows.

## Current scope

The overview is a presentation foundation. Metrics and activity remain explicitly unavailable until authenticated backend endpoints are connected. It does not implement authentication, authorization, tenant selection, payment actions, subscriber operations or network commands.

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
