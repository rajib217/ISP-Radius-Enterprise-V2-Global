# Frontend Architecture

## Status and scope

This document defines the approved frontend direction for ISP RADIUS Enterprise V2 Global. It is an implementation specification, not a claim that a frontend application already exists. Backend implementation remains the current priority. Frontend work starts after the backend/API contracts and security boundaries needed by each screen are stable.

The first product target is an operator console for the on-premises Ubuntu Server 24.04 LTS deployment. The architecture must not prevent a later managed or multi-tenant SaaS offering.

## Approved technology direction

| Concern | Standard | Reason |
|---|---|---|
| Application framework | Next.js App Router | Routing, layouts, server/client component boundaries and production application structure |
| UI runtime | React | Component-based interface |
| Language | TypeScript, strict mode | Compile-time contracts and safer refactoring |
| Styling | Tailwind CSS | Consistent responsive styling and design tokens |
| Component system | shadcn/ui | Accessible, source-owned components that can be customized |
| Server state | TanStack Query | Cache, background refresh, invalidation and mutation lifecycle |
| Data tables | TanStack Table | Sorting, filtering, visibility and server-driven table state |
| Large-list rendering | TanStack Virtual | Render only visible rows for large subscriber/session lists |
| Forms | React Hook Form + Zod | Typed form state and schema validation |
| Local UI state | Zustand only where justified | Small shared client-side state; do not mirror server data |
| Charts | Apache ECharts | Operational and financial visualizations |
| Icons | Lucide via the component system | Consistent iconography |
| Component workbench | Storybook | Document and review reusable components |
| Unit/component tests | Vitest + React Testing Library | Fast component and behavior tests |
| Browser E2E | Playwright | Critical workflow and browser regression coverage |

Use the current stable compatible releases when the frontend is bootstrapped. Record exact versions in the frontend package lockfile and update them deliberately. Do not create a frontend package or choose a package manager as part of this documentation-only change.

## Application boundaries

1. The browser communicates only with the authenticated operator API/BFF over HTTPS and the configured same-origin deployment route.
2. FastAPI remains the authority for business rules, identity, tenant scope, permissions, validation, audit, rate limits and durable state.
3. Next.js is the presentation/application layer. It must not duplicate RADIUS, billing, authorization or network-device business logic.
4. Do not create an unrestricted generic proxy. Any server-side route used as a BFF must be narrow, explicitly allowlisted and separately reviewed.
5. Never expose PostgreSQL credentials, monitoring bearer tokens, service API keys, SMTP credentials, signing keys or other server secrets to browser code, public environment variables, HTML or source maps.
6. Do not put sensitive API responses, session credentials or CSRF tokens in localStorage or sessionStorage.
7. Tenant context is derived by the backend from the authenticated operator session. The browser must not choose or override a tenant ID.
8. The existing HttpOnly operator session cookie remains unreadable to JavaScript. State-changing browser requests follow the existing CSRF cookie and `X-CSRF-Token` contract.
9. Keep API response types generated or checked against the backend's published OpenAPI contract where available. Do not hand-maintain duplicate business schemas without a documented reason.
10. Unknown capability identifiers and unknown permission values fail closed.

## Rendering and data-fetching rules

- Prefer Server Components for static layout, navigation shells and safe server-rendered presentation that does not require browser interaction.
- Use Client Components only for interactive controls, charts, forms, live refresh and browser APIs.
- Keep client component boundaries small. Do not turn the entire application into one client-side component.
- Use TanStack Query for interactive server state that needs caching, polling, mutation invalidation or coordinated refresh.
- Use server-side pagination, filtering and sorting for subscriber, session, audit, invoice and event directories.
- Do not download all subscribers or sessions to the browser. A 100,000-subscriber deployment must remain usable without transferring the full dataset.
- Virtualize long visible lists, but retain server-side pagination and bounded API responses.
- Use backend-provided aggregate endpoints for overview cards and charts. Do not calculate authoritative financial totals or tenant-wide metrics from a partial browser page.
- Use explicit stale-time, refresh interval, cancellation and retry policies. Respect HTTP 429 `Retry-After`; never retry in a tight loop.
- Do not assume real-time transport exists. Use polling initially where supported. Adopt SSE or WebSocket only after a versioned backend event/stream contract, authorization model, reconnect behavior and load limits are documented.
- Keep sensitive operator responses out of persistent browser caches and ensure logout clears in-memory query state.

## Feature and route organization

Organize by product domain, not by a large flat collection of generic components. Expected areas include:

- Overview and operations dashboard
- Subscribers and service plans
- AAA, authentication outcomes and sessions
- NAS/BNG inventory and network adapters
- OLT/ONU inventory and access-network views
- Billing, invoices, payments and financial reports
- Notifications and support work queues
- Staff, roles, tenant administration, audit and settings

Each feature owns its route-level UI, API hooks, schemas, tests and domain-specific components. Shared design-system components live separately and must not import feature modules.

## Security and authorization

- Follow `docs/FRONTEND_INTEGRATION.md` and `docs/OPERATOR_CONSOLE_SECURITY.md` as mandatory contracts.
- The backend is the final authorization enforcement point. Hiding a button is usability, not security.
- Build navigation and action visibility from server-provided effective permissions or capability responses, never from hard-coded assumptions about a role name.
- Handle 401 (session expiry), 403 (permission/MFA denial), 409 (business conflict), 422 (validation), 429 (rate limit) and 503 (temporary service failure) distinctly.
- Show correlation/request IDs where supplied, without exposing internal secrets.
- Destructive, financial and network-disruptive actions require a permission-aware confirmation preview, impact summary, reason where required, and clear final result. Never optimistically report success before the backend confirms it.
- First browser release of monitoring remains read-only unless a separately reviewed backend contract authorizes additional actions.

## Performance and scale

- Set explicit budgets for initial JavaScript, route payloads, table response sizes and chart data points during implementation.
- Split heavy charting and rarely used administration screens by route or component.
- Avoid unnecessary global state and avoid rerendering entire tables on a single row update.
- Debounce search input while keeping server query parameters deterministic.
- Use cursor or bounded offset pagination according to the backend endpoint contract; do not invent cursor semantics in the UI.
- Provide manual refresh and show last-updated timestamps for operational data.
- Charts must use bounded, aggregated time-series responses rather than raw accounting-event dumps.
- Measure performance with representative tenant data and slow network/device profiles before release.

## Accessibility and responsive behavior

- Target WCAG 2.2 AA for core operator workflows.
- All interactive controls must work by keyboard and have visible focus.
- Use semantic headings, landmarks, labels, table headers and accessible dialog behavior.
- Never communicate status by color alone. Pair semantic color with text and/or an icon.
- Support desktop-first operations while keeping critical workflows usable on tablet and mobile.
- Respect reduced-motion preferences and avoid animation that obscures rapidly changing operational values.

## Quality gates

Before a feature is accepted:

1. TypeScript strict checks and lint pass.
2. Unit/component tests cover meaningful states and interactions.
3. Playwright covers critical user journeys and authorization-denial behavior.
4. Visual review covers desktop, tablet and mobile breakpoints.
5. Loading, empty, stale, error, permission-denied and session-expired states are implemented.
6. Keyboard-only and automated accessibility checks pass; manual review covers dialogs, tables and charts.
7. Network requests are bounded and tenant scope is verified server-side.
8. Browser bundles and source maps contain no service secrets or monitoring credentials.
9. Performance is measured with realistic large-tenant fixtures.
10. API contract changes are documented and reviewed before UI assumptions are changed.

## Implementation sequence

1. Confirm backend operator API/OpenAPI coverage and frontend integration contracts.
2. Bootstrap the Next.js application, strict TypeScript, lint/test tooling and shadcn/ui configuration.
3. Implement tokens, application shell, authentication/session handling and permission-aware navigation.
4. Implement read-only overview and session monitoring against the existing BFF.
5. Add subscriber and network inventory views only as corresponding API contracts are ready.
6. Add billing and financial screens only after billing API semantics and permissions are stable.
7. Add live updates only after a documented stream contract and operational load tests.
8. Complete security, accessibility, performance and deployment gates before production rollout.

## Related specifications

- [Frontend Integration Contract](FRONTEND_INTEGRATION.md)
- [Enterprise UI/UX Design System](UI_UX_DESIGN_SYSTEM.md)
- [Operator Console Security Boundary](OPERATOR_CONSOLE_SECURITY.md)
- [Architecture](ARCHITECTURE.md)
- [Project State](PROJECT_STATE.md)
