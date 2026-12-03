# Community Brief infrastructure

`bootstrap.bicep` creates a resource group. `main.bicep` defines the resources in that group. The dev, staging and production parameter files are starting points for independent deployments.

Provide these values through your local environment or deployment secret store when building the parameter files.

- `JWT_SECRET_KEY`
- `VITE_CLIENT_ID`
- `VITE_TENANT_ID`
- `VITE_ENTRA_API_SCOPE`

Set `COMMUNITY_BRIEF_CORS_ORIGINS` to a comma-separated list of trusted frontend origins for dev or production. Dev defaults to local frontend origins. Configure staging origins, custom domains, migration identities and any resource-name overrides in your own deployment configuration. Use a short, lowercase alphanumeric `appName` where necessary to meet Azure naming and uniqueness requirements. Set the same value in bootstrap and main deployments.

Build the templates and parameter files to check syntax before reviewing the Azure what-if output for your target resource group. Supply temporary values when compiling locally and keep generated parameter JSON outside source control because it can contain the JWT secret.
