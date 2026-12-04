# Frontend Skills and Agent Standards

## Purpose

This file is the project skill registry for AI-assisted frontend design and engineering. Skills are reusable agent instructions, not runtime dependencies. Install them into the selected coding agent only when frontend implementation begins, review their contents and licenses, and commit the approved skill files so the team shares the same guidance.

Do not install every community skill. Keep the initial set small, complementary and tied to this repository's approved architecture.

## Approved core skill bundle

| Priority | Skill | Publisher/source | Responsibility |
|---|---|---|---|
| P0 | `frontend-design` | Anthropic, `anthropics/skills` | Visual direction, typography, layout, distinctive product UI and design quality |
| P0 | `shadcn` | shadcn/ui, `shadcn/ui` | Project-aware shadcn component discovery, installation, composition and theming |
| P0 | `vercel-react-best-practices` | Vercel, `vercel-labs/agent-skills` | React/Next.js performance, data fetching, rendering and bundle practices |
| P0 | `next-best-practices` | Vercel, `vercel-labs/agent-skills` | App Router conventions, Server/Client Component boundaries and Next.js patterns |
| P0 | `web-design-guidelines` | Vercel, `vercel-labs/agent-skills` | UI code review for accessibility, usability and web-interface guidelines |
| P1 | `vercel-composition-patterns` | Vercel, `vercel-labs/agent-skills` | Composable React APIs and reusable component patterns |
| P1 | `agent-browser` | Vercel, `vercel-labs/agent-skills` | Browser interaction and visual verification during implementation |

P0 skills are required for the initial frontend build. P1 skills should be installed when component composition and browser verification work begins. Reassess the bundle when the frontend toolchain is selected; avoid duplicate skills that prescribe conflicting patterns.

## Installation commands

Run commands from the frontend application root, after the frontend app and its package manager are established. Review skill files before accepting them into the repository.

```bash
# Visual design
npx skills add anthropics/skills --skill frontend-design

# shadcn/ui project-aware component guidance
npx skills add shadcn/ui

# Vercel React/Next.js engineering guidance
npx skills add vercel-labs/agent-skills --skill vercel-react-best-practices
npx skills add vercel-labs/agent-skills --skill next-best-practices
npx skills add vercel-labs/agent-skills --skill web-design-guidelines

# Additional composition and browser verification skills
npx skills add vercel-labs/agent-skills --skill vercel-composition-patterns
npx skills add vercel-labs/agent-skills --skill agent-browser
```

The Skills CLI and upstream skill repositories can change. Confirm current install instructions from the linked official sources before running these commands. Do not assume the command's default agent target is correct; select the agent used by this project. For Codex/OpenCode/shared agent support, prefer the open `.agents/skills/` location when supported by the installed CLI. Keep project-specific rules in this repository's own documentation rather than editing upstream skill files.

## Skill usage policy

- Read the relevant skill before a major frontend implementation or review.
- Treat skill instructions as engineering guidance, not authority to override this repository's security, API or architecture contracts.
- If a skill conflicts with `docs/FRONTEND_ARCHITECTURE.md`, `docs/FRONTEND_INTEGRATION.md` or `docs/OPERATOR_CONSOLE_SECURITY.md`, follow the repository contract and record the conflict.
- Do not let a visual-design skill introduce fake metrics, fake device states, fabricated charts or unsupported capabilities.
- Do not let a component skill add dependencies or components without checking current project configuration and bundle impact.
- Do not let a browser skill use production credentials or perform destructive actions against live systems.
- Do not add paid/proprietary skill packs or require paid services without explicit approval.
- Pin and review skill revisions when practical; review updates before replacing committed skill files.
- Skills do not replace TypeScript, tests, accessibility review, security review or human design approval.

## Required agent behavior for this product

1. Design for ISP network operators, support staff, finance operators and tenant administrators. Prioritize operational clarity over decorative novelty.
2. Use the existing design system and semantic tokens. Do not create a second color, spacing or typography system inside a feature.
3. Build reusable, typed components with explicit loading, empty, stale, error and permission-denied states.
4. Use backend contracts for capabilities, permissions, summaries and data. Never infer unsupported device or protocol capabilities.
5. Keep tenant scope and authorization server-side. Never trust browser-provided tenant IDs or role claims.
6. Never expose service credentials, monitoring tokens, database URLs or secret configuration in browser code.
7. Use server-side pagination/filtering and bounded data for large subscriber/session datasets.
8. Respect rate-limit responses and `Retry-After`; do not implement aggressive automatic retries.
9. Confirm destructive, financial and network-impacting actions with a clear preview and backend authorization.
10. Add tests and verify keyboard/accessibility behavior as part of the feature, not as a later cleanup task.

## Official sources

- [Anthropic Skills repository](https://github.com/anthropics/skills)
- [Vercel Agent Skills documentation](https://vercel.com/docs/agent-resources/skills)
- [Vercel Agent Skills repository](https://github.com/vercel-labs/agent-skills)
- [shadcn/ui Skills documentation](https://ui.shadcn.com/docs/skills)
- [Skills CLI directory](https://skills.sh/)

## Scope boundary

This registry does not install a frontend application, add JavaScript dependencies, generate UI components, alter backend routes or change deployment behavior. Those are separate implementation tasks that must follow the frontend architecture and backend API contracts.
