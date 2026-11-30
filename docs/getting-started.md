# Get started with Sonic Brief

Sonic Brief records or uploads files in the browser, admits them through the API, and processes them asynchronously in the Azure Functions worker.

## Prerequisites

- Node.js and Python versions from [the CI configuration](../azure-pipelines.yml), and the pnpm version in [the frontend manifest](../frontend_app/package.json).
- Azure Functions Core Tools v4 to run the worker.
- For a signed-in, end-to-end run, configure your own Entra app registration, storage and queues, Cosmos DB, Speech and model deployments. Use a development environment and fictional content.

## Start the components

1. Follow the [API quickstart](../backend_app/QUICKSTART.md) to configure and start the backend.
2. Follow the [worker quickstart](../az-func-audio/QUICKSTART.md) to configure queue processing and start the Functions host.
3. Follow the [frontend quickstart](../frontend_app/QUICKSTART.md), then open `http://localhost:3000` and sign in.
4. Choose a template and record a short fictional meeting or upload a sample file. Open **My Files** to follow processing and review the transcript and analysis when ready.

Use matching Cosmos database, container prefix, storage account, uploads container and queue settings for the API and worker. Keep local settings files and credentials out of Git.

For browser checks that use fictional fixtures instead of live cloud services, see the [browser test guide](../frontend_app/e2e/README.md).
