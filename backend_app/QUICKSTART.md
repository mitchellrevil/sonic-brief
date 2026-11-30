# API quickstart

Use Python 3.11. From `backend_app/`, create and activate a virtual environment, then install the runtime dependencies.

```sh
python -m venv .venv
```

Activate with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash before installing and starting the API.

```sh
python -m pip install -r requirements.txt
```

Add your development values to `.env`. The required service settings include `AZURE_COSMOS_ENDPOINT`, `AZURE_STORAGE_ACCOUNT_URL` and `AZURE_OPENAI_ENDPOINT`. Set a unique `JWT_SECRET_KEY` and configure credentials or identity for your development services. Match the worker’s Cosmos database, container prefix, storage and queue settings. For Entra sign-in, also set `VITE_CLIENT_ID`, `VITE_TENANT_ID` and `VITE_ENTRA_API_SCOPE` to the same values as the frontend.

```sh
python -m uvicorn app.main:app --reload --port 8000
```

Check `http://localhost:8000/health/ready` and open `http://localhost:8000/docs` for the API schema. Install `requirements-test.txt` and run `python -m pytest tests` for local tests.

See the [API reference](README.md) for component responsibilities and settings.
