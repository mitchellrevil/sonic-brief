"""Readiness identifies the release loaded by this worker process."""

import json
import os
from pathlib import Path

import azure.functions as func

blueprint = func.Blueprint()
base_dir = str(Path(__file__).resolve().parents[1])


def _read_packaged_release() -> str:
    try:
        return Path(base_dir, "release.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# Capture at import so an old process cannot report a newly replaced package.
PACKAGED_RELEASE = _read_packaged_release()


@blueprint.function_name(name="WorkerReadiness")
@blueprint.route(
    route="health/ready", methods=["GET"], auth_level=func.AuthLevel.FUNCTION
)
def worker_readiness(req: func.HttpRequest) -> func.HttpResponse:
    """Identify the package actually loaded by the worker before deploying its API."""
    release = PACKAGED_RELEASE
    ready = bool(release) and release == os.environ.get("SONIC_RELEASE")
    return func.HttpResponse(
        json.dumps({"status": "ok" if ready else "not_ready", "release": release}),
        status_code=200 if ready else 503,
        mimetype="application/json",
    )
