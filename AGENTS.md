# ApplyOn development rules

ApplyOn is an autonomous AI job-search agent. Existing services are Telegram bot, FastAPI API, PostgreSQL, Redis, n8n, and the vacancy searcher. Preserve their behavior and Docker services unless a change is explicitly required.

## Communication

- Write all explanations, implementation summaries, progress comments, reports, warnings, architecture notes, and final responses to the user in Russian.
- Keep code, identifiers, filenames, API fields, and technical names in English where appropriate; do not translate code unnecessarily.
- Keep explanations concise and practical.

## Mini App boundary

- Build the Telegram Mini App only under `miniapp/`.
- Use React + TypeScript + Vite and a mobile-first Telegram Mini App approach.
- Keep domain/business logic, API access, and presentation separate. Components must not call APIs directly.
- Map API DTOs to ViewModels before rendering: `API DTO -> mapper -> ViewModel -> UI`.
- Use an Action Dispatcher/domain commands for user actions.
- Keep AI decisions and user decisions as separate states. `APPLY` is a recommendation, not an application.
- Right swipe means interest only; an application requires explicit confirmation. Left swipe means dislike. Undo restores the previous card.
- Vacancy details must retain and display the original vacancy URL.

## Configuration and extensibility

- UI must be config-driven: use registries for blocks, actions, and screens; configure navigation, swipe behavior, confirmation flows, visibility, ordering, and density.
- Do not hardcode user-facing copy in components. Keep copy/text, design/theme tokens, and feature flags in separate modules.
- Access Telegram theme data through an adapter layer.
- Design the frontend for future remote UI configuration from `/api/ui-config`; UI configuration must later be replaceable by admin-managed configuration without changing core business logic.

## Compatibility and verification

- Do not modify existing bot, searcher, PostgreSQL, Redis, n8n logic, or backend contracts without explicit need.
- Do not expose secrets or commit `.env` changes.
- After every Mini App change, run typecheck and build; fix all errors before finishing.
