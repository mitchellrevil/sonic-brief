# Frontend reference

The frontend uses React, Vite, TanStack Router and TanStack Query. Route files live in `src/routes/`, feature code lives in `src/features/`, and cross-feature flows such as the recording library live in `src/workflows/`.

The app handles browser recording, uploads, template selection, file review and sharing. The API enforces permissions and coordinates processing. Browser runtime settings are read through `src/config/runtime-config.ts`; see the [quickstart](QUICKSTART.md) for the local Entra and API settings.

- Run `pnpm test` for Vitest and `pnpm run type-check` for TypeScript.
- Use the [browser test guide](e2e/README.md) to select a Playwright suite.
- See the [Get Started guide](../docs/getting-started.md) for the three-component setup.
