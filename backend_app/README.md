# API reference

The FastAPI backend owns authentication, permissions, templates, upload admission, job records, file access and the APIs used by the frontend. Its entry point is `app.main:app`. Routes live in `app/api/v1/routes/`, while service and repository modules own business logic and storage access.

Pydantic settings in `app/core/config.py` read local configuration and environment variables. Set storage and Cosmos connection details for a development environment and use matching queue and container settings with the [worker](../az-func-audio/README.md). Cloud processing starts from queued jobs, and readiness is reported at `/health/ready`.

See the [API quickstart](QUICKSTART.md) for local setup and test commands.
