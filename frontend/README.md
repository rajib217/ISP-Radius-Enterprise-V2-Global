# ISP RADIUS Operator Console

Next.js App Router frontend for the ISP RADIUS Enterprise operator console.

## Stack

- React 19 and Next.js 16 App Router
- Strict TypeScript
- Tailwind CSS 4
- daisyUI 5.8.3 with project-specific light and dark themes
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

daisyUI is the primary component vocabulary for cards, badges, alerts, navigation and form controls. Tailwind utilities handle layout and precise responsive composition. Project themes are named `radiuslight` and `radiusdark`; component colors use daisyUI semantic tokens rather than hard-coded palette classes wherever possible.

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

A reproducible npm lockfile and executed lint, type-check and production build results are required before production readiness.
