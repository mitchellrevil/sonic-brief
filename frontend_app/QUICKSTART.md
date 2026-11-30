# Frontend quickstart

Use the Node.js version in [CI](../azure-pipelines.yml) and the pinned pnpm version in [package.json](package.json).

From `frontend_app/`:

```sh
pnpm install --frozen-lockfile
```

For a signed-in local run, create `.env.local` with your development values:

```ini
VITE_API_URL=http://localhost:8000
VITE_CLIENT_ID=<your-spa-app-id>
VITE_TENANT_ID=<your-tenant-id>
VITE_ENTRA_API_SCOPE=api://<your-api-app-id>/access_as_user
```

Configure the matching Entra settings in the API and register `http://localhost:3000/auth-redirect.html` as a SPA redirect URI. Frontend environment variables are included in the browser build, so keep secrets in the API or worker settings.

Start the development server with `pnpm dev` and open `http://localhost:3000`.

```sh
pnpm run type-check
pnpm test
pnpm build
```

See the [frontend reference](README.md) and [browser test guide](e2e/README.md).
