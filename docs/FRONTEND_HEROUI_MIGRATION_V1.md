# HeroUI v3 Migration Plan

Status: Core operator screens migrated to HeroUI v3. DaisyUI dependency and theme plugin removed; CI validation is required for this token migration.

## Why HeroUI v3

The operator console targets React 19 and Tailwind CSS 4, which are the current HeroUI v3 requirements. HeroUI v3 uses React Aria Components for keyboard navigation, focus management and screen-reader semantics. It also uses compound components and CSS-based transitions, with no application-wide provider required.

## Pinned packages

- `@heroui/react` 3.2.9
- `@heroui/styles` 3.2.9
- `react-aria` 3.54.0
- `react-aria-components` 1.23.0

The HeroUI stylesheet is imported after Tailwind CSS in `src/app/globals.css`.

## Current migration coverage

- Login: HeroUI Input, Button, Spinner, Alert, Chip, Card and Select/ListBox for workspace selection.
- Session gate: HeroUI Spinner, Card, Chip, Alert and Button.
- Account menu: HeroUI Dropdown compound components, Button and Chip; logout still uses the existing CSRF-protected backend contract.
- Overview: HeroUI Card, Chip, Alert and Button; navigation and remaining layout are native semantic elements with Tailwind composition.

## Migration rules

1. Migrate existing screens in small, reviewable steps. Do not combine a wholesale visual redesign with authentication logic changes.
2. Prefer HeroUI components for buttons, inputs, selects, alerts, chips, dropdowns, dialogs, tables and feedback states.
3. Keep Tailwind utilities for layout, spacing, responsive composition and project-specific visual details.
4. Do not introduce daisyUI classes or theme tokens. Shared base surface tokens are defined in the project theme layer and consumed through Tailwind utilities.
5. Do not introduce new daisyUI-specific UI while migration is in progress.
6. Preserve the existing backend authentication contracts, HttpOnly session behavior, CSRF handling, tenant selection and fail-closed session gate.
7. Validate with ESLint and strict TypeScript during the migration. Run the production build and browser accessibility checks after the component migration is complete.

## Completion gates

- No daisyUI component classes, theme plugin or dependency remain.
- HeroUI light and dark tokens are aligned with the ISP RADIUS design system.
- Login, MFA, session gate, account menu and overview are checked at mobile and desktop breakpoints.
- Keyboard-only navigation, focus visibility, screen-reader labels and reduced-motion behavior are checked.
- npm lockfile is committed and CI lint, type-check, production build and browser tests pass.


## Reusable operator design system

- Added shared page heading, metric card, section panel and empty-state primitives in `src/components/operator-design-system.tsx`.
- Added an accessible light/dark theme toggle that switches project-owned surface and foreground tokens.
- Refactored the overview to consume shared primitives rather than duplicating panel and empty-state markup.
- Theme preference currently applies for the active page session; persistent user preference and organization policy are separate follow-up work.
