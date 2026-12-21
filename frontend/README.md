# ISP RADIUS Operator Console

Initial Next.js App Router foundation for the ISP RADIUS Enterprise operator console.

## Requirements

- Node.js 22 or newer
- npm 10 or newer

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

## Current scope

This is a presentation foundation only. The overview deliberately displays unavailable values until authenticated backend endpoints are connected. It does not implement authentication, authorization, tenant selection, payment actions, subscriber operations or network commands.

## Mandatory integration rules

- Backend remains authoritative for identity, tenant scope, permissions, business state and audit.
- Use same-origin HTTPS operator endpoints only.
- Never send a tenant ID from the browser.
- Never expose service credentials, database credentials, monitoring tokens or provider secrets.
- The operator session must remain an HttpOnly cookie.
- State-changing requests must follow the CSRF cookie and `X-CSRF-Token` contract.
- Do not show payment success until the backend confirms canonical verified state.
- Follow `../docs/FRONTEND_ARCHITECTURE.md`, `../docs/FRONTEND_INTEGRATION.md` and `../docs/OPERATOR_CONSOLE_SECURITY.md`.

The package versions are pinned in `package.json`. A reproducible npm lockfile and executed build/test results are required before production readiness.
