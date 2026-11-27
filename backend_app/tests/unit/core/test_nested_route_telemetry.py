from fastapi import APIRouter, FastAPI

from app.core import telemetry


def test_nested_route_names_are_preserved_but_identifiers_stay_redacted(monkeypatch):
    monkeypatch.setattr(telemetry, "_safe_segments", frozenset())
    monkeypatch.setattr(telemetry, "_diagnostics_enabled", False)
    router = APIRouter(prefix="/templates")
    router.add_api_route("/{template_id}/versions", lambda template_id: {})
    api = APIRouter(prefix="/api/v1")
    api.include_router(router)
    app = FastAPI()
    app.include_router(api)

    telemetry.instrument_api(app)

    assert telemetry.safe_path("/api/v1/templates/private-meeting/versions") == "/api/v1/templates/[id]/versions"
    assert telemetry.safe_path("/api/v1/templates/{template_id}/versions") == "/api/v1/templates/[id]/versions"
