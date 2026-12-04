# Enterprise UI/UX Design System

## Product experience principles
- Optimize for operator clarity, safe action and fast diagnosis, not visual novelty.
- Use progressive disclosure: summary first, operational detail on demand.
- Keep high-frequency workflows keyboard-friendly and low-friction.
- Make destructive, financial and network-disruptive actions explicit, reviewable and auditable.
- Every chart must answer a decision question and link to the records behind its aggregate.
- Never communicate health using color alone; pair status colors with labels and icons.
- Support desktop operations first while remaining usable on tablets and mobile.
- Keep visual density high enough for NOC/operator work without sacrificing readable typography or clear hierarchy.

## Information architecture
1. **Overview:** organization health, subscriber trends, revenue, collection, active sessions and critical alerts.
2. **Subscribers:** directory, profile, credentials lifecycle, services, invoices, payments, sessions and support history.
3. **AAA & Sessions:** NAS/BNG inventory, authentication outcomes, accounting events, live sessions, CoA and disconnect operations.
4. **Network:** sites, routers/BNGs, OLTs, PON ports, ONUs/ONTs, topology, telemetry and device tasks.
5. **Billing & Finance:** products/plans, invoices, receipts, payment allocation, credit notes, refunds, ledger, reconciliation, receivables, payables and reports.
6. **Support:** tickets, outages, customer communication and work queues.
7. **Analytics:** network, subscriber, service quality and financial analysis.
8. **Administration:** tenants, staff, roles, audit, integrations, automation and system settings.

## Visual system
- Use a restrained neutral foundation with one primary brand color and semantic status colors.
- Establish consistent spacing, typography, elevation, border, radius and focus tokens as code before building screens.
- Use tabular numerals for currency, counters, IDs and measurements.
- Use consistent currency, timezone, date and number formatting per tenant.
- Tables need saved filters, sorting, pagination, column controls, export permissions and clear empty/error/loading states.
- Forms need inline validation, server-error mapping, unsaved-change protection and accessible labels.
- Dashboards must offer date range, comparison period, timezone and filter context.
- Define semantic design tokens for surface, text, border, focus, interactive, success, warning, danger and informational states. Components must consume tokens rather than hard-coded colors.
- Support dark and light themes from the same semantic token model. Theme must not change the meaning of status colors.
- Use a consistent type scale, spacing scale, radii, elevation and motion duration. Document tokens in code before broad screen implementation.
- Prefer Lucide icons and consistent icon sizing. Icons must have accessible names when they convey meaning; decorative icons are hidden from assistive technology.

## Component standards
- Application shell: tenant-aware organization context, primary navigation, breadcrumbs, global search/command access, operator menu and system status.
- KPI cards: label, value, unit, comparison context, data freshness and drill-down link where available.
- Data tables: server-side filtering/sorting/pagination, column visibility, stable row identity, bulk selection with permission checks, and explicit result counts.
- Status indicators: text label plus icon/shape; never color alone.
- Forms: field-level labels/help/errors, server validation mapping, disabled/submitting states and unsaved-change handling.
- Dialogs: focus trap, Escape behavior when safe, descriptive title, explicit cancel/confirm actions and no destructive default focus.
- Notifications: distinguish success, warning, error and informational feedback; persistent failures must remain discoverable.
- Charts: accessible summary, legend, units, time range, source freshness and equivalent tabular data.
- Empty states: explain why no data appears and offer only an action the current user is authorized to perform.

## Chart and analytics standards
- Select chart type based on the question: line for time trends, bar for category comparisons, stacked bar only for composition over time, histogram for distributions, cohort/retention views for churn, and tables for exact financial reconciliation.
- Show units, time window, aggregation, timezone, source freshness and missing-data gaps.
- Do not use 3D charts, misleading truncated axes or dual axes without a clear reason.
- Provide accessible legends, data tables and drill-down paths.
- Revenue charts must distinguish invoiced, collected, recognized and outstanding amounts.
- Bandwidth charts must distinguish bits/s from bytes/s and clearly state interface/direction and sampling interval.
- Avoid aggregating incomparable currencies or timezones.
- Use Apache ECharts for complex operational and financial charts. Keep datasets bounded and aggregated by the backend; never send raw accounting event histories to a chart.
- Preserve meaningful gaps in telemetry. Do not draw missing samples as zero unless the API explicitly defines zero as the correct value.
- Every chart must have a text summary and a table or equivalent accessible data representation.

## Operational safety
- CoA, disconnect, ONU disable, port shutdown, bulk changes and credential resets require permission checks and a confirmation preview.
- Preview target count, expected impact, selected device and rollback/compensation path where available.
- Use idempotency keys for retryable commands and show request/response correlation IDs.
- Display unsupported capability as unsupported, never as success.
- Audit actor, tenant, timestamp, target, before/after state, reason and result for privileged actions.
- Do not make the interface imply that a queued command has completed. Distinguish queued, running, succeeded, failed, timed out and unknown outcomes when the backend exposes them.

## Accessibility and quality gates
- Target WCAG 2.2 AA for core workflows.
- Full keyboard navigation, visible focus, semantic headings and screen-reader labels.
- Responsive behavior must preserve essential information and safe action controls.
- Each screen requires design review, empty/loading/error/permission-denied states and automated component tests.
- Use realistic data fixtures and verify currency rounding, large counters, long names and timezone boundaries.
- Test keyboard-only operation, zoom/reflow, focus order, dialogs, table navigation and chart alternatives.
- Respect reduced-motion settings and avoid flashing or rapidly animated status treatments.

## Approved frontend implementation baseline
The frontend technology and application boundaries are defined in [Frontend Architecture](FRONTEND_ARCHITECTURE.md). The approved direction is Next.js App Router, React, strict TypeScript, Tailwind CSS, shadcn/ui, TanStack Query, TanStack Table, TanStack Virtual, React Hook Form, Zod and Apache ECharts. Use Storybook for reusable component review and Playwright for browser-level workflow tests.

The project-specific agent skill registry is maintained in [Frontend Skills](FRONTEND_SKILLS.md). Skills guide implementation but never override backend API, security, tenant-isolation or accessibility contracts.
