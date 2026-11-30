# E2E (Playwright)

This folder contains Playwright end-to-end tests.

## CI browser checks

Run `pnpm exec playwright test --config playwright.ci.config.ts` from
`frontend_app`. Install `backend_app/requirements.txt` into Python 3.11 first;
set `E2E_PYTHON` to its executable if it is not the default `python`.

This suite uses synthetic data and starts one frontend server and one local API.
It covers telemetry, analytics, recording names and storage, upload recovery and
credential sessions without Azure resources or sign-in credentials. Two workers
run independent files concurrently; tests within each file remain serial because
the credential tests reset shared API state. Each test gets a fresh browser context.
Failure traces and screenshots are included in `playwright-report/ci`.

To run only the credential-session checks with the local API:

```sh
pnpm exec playwright test --config playwright.ci.config.ts dependency-regressions.spec.ts
```

The browser-specific Vite configuration discovers harness dependencies and warms
their source files before navigation. It uses a separate cache and inherits the
application's plugins and settings. Credential tests wait for the document and
assert the API session and visible page, avoiding a wait for external fonts.

The SDK acceptance test flushes through the production reload lifecycle hook
instead of waiting for each export interval. Native timers still deliver uncaught
errors and rejected promises. The separate outage test checks scheduled exports
and buffer saturation with controlled time.

## Mocked browser checks

These checks start only Vite and use browser fixtures or mocked network replies.

```sh
pnpm exec playwright test --config e2e/playwright.mocked.config.ts
```

Pass a spec filename such as `recording-drafts.spec.ts` to run one area.

## Offline checks

Build the frontend with the API URL unset, then run the offline suite against the
generated service worker and its local fixture server.

```sh
pnpm build
pnpm exec playwright test --config e2e/playwright.offline.config.ts
```

## Signed-in checks

The default config serves signed-in tests with role-based credentials.

### How auth works

Tests use cookie-based sessions from the FastAPI backend.

- `e2e/global-setup.ts` logs in once per role via the `loginPath` configured in `e2e/utils/config.ts`
- It writes Playwright storage state files:
  - `e2e/storageState.anon.json`
  - `e2e/storageState.user.json`
  - `e2e/storageState.editor.json`
  - `e2e/storageState.admin.json`

These files contain cookies for the backend origin and optional localStorage hints for the frontend origin.

### Required environment variables

By default, provide credentials via env vars:

- `E2E_USER_EMAIL`, `E2E_USER_PASSWORD`
- `E2E_EDITOR_EMAIL`, `E2E_EDITOR_PASSWORD`
- `E2E_ADMIN_EMAIL`, `E2E_ADMIN_PASSWORD`

Optional:
- `E2E_FRONTEND_URL` (default `http://localhost:3000`)
- `E2E_BACKEND_URL` (default `http://localhost:8000`)

### Optional password file

If you have a local file with `email,password` lines (for example `.env.passwords` in repo root), you can opt in:

- `E2E_USE_PASSWORDS_FILE=1`
- `E2E_PASSWORDS_FILE=.env.passwords` (optional; defaults to `.env.passwords`)

The setup infers roles from email local-parts (`admin@...`, `editor@...`, otherwise `user`).

### Running

Start the backend and frontend, then run:

- `pnpm exec playwright test`

If you hit HTTP 429 during setup, start the backend with `DISABLE_LOGIN_RATE_LIMITER=1` for E2E runs.
