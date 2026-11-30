from types import SimpleNamespace
from unittest.mock import AsyncMock
from datetime import UTC, datetime
from base64 import urlsafe_b64decode
import uuid
import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.v1.routes import activity, analytics
from app.core.auth import PermissionContext, get_permission_context, require_admin
from app.core.rate_limit import standard_rate_limit
from app.models.permissions import get_permission_level


def report_app(monkeypatch, user):
    app = FastAPI()
    app.state.config = SimpleNamespace(teams_recordings_enabled=False)
    app.state.cosmos_service = object()
    repository = SimpleNamespace(
        rows=AsyncMock(return_value=[]),
        coverage=AsyncMock(return_value={"status": "unknown"}),
        actor_names=AsyncMock(return_value={}),
    )
    monkeypatch.setattr(activity, "ActivityRepository", lambda _: repository)
    app.include_router(activity.router)
    app.include_router(analytics.router)
    from app.core.error_handlers import register_error_handlers

    register_error_handlers(app)
    app.dependency_overrides[get_permission_context] = lambda: PermissionContext(
        user=user,
        permission_level=get_permission_level(user["permission"]),
        permission_str=user["permission"],
    )
    app.dependency_overrides[standard_rate_limit] = lambda: None
    return TestClient(app), repository


@pytest.mark.parametrize("permission", ["Editor", "User", "Public"])
def test_reporting_rejects_lower_roles_before_repository_access(monkeypatch, permission):
    client, repository = report_app(
        monkeypatch, {"permission": permission, "business_unit_ids": ["unit-a"]}
    )
    assert client.get("/analytics/adoption").status_code == 403
    assert client.get("/analytics/activity").status_code == 403
    assert client.get("/analytics/activity?user_id=other").status_code == 403
    assert client.get("/analytics/adoption?business_unit_id=unit-b").status_code == 403
    assert client.get("/analytics/adoption?user_id=other").status_code == 403
    repository.rows.assert_not_called()
    repository.coverage.assert_not_called()
    repository.actor_names.assert_not_called()


@pytest.mark.parametrize("permission", ["Admin", "Moderator"])
def test_admin_user_adoption_filters_retained_daily_summaries(monkeypatch, permission):
    client, repository = report_app(monkeypatch, {"permission": permission})
    assert (
        client.get(
            "/analytics/adoption?user_id=user-a&feature=analysis_edit"
        ).status_code
        == 200
    )
    assert repository.rows.call_args.kwargs["kind"] == "daily"
    assert repository.rows.call_args.kwargs["user_id"] == "user-a"
    assert repository.rows.call_args.kwargs["feature"] == "analysis_edit"


def test_missing_coverage_stays_unknown_and_disabled_teams_is_unavailable(monkeypatch):
    client, _ = report_app(monkeypatch, {"permission": "Admin"})
    response = client.get("/analytics/adoption").json()
    assert response["coverage"]["status"] == "unknown"
    assert response["total_uses"] is None
    feature = next(
        row for row in response["features"] if row["feature"] == "teams_import"
    )
    assert feature["availability"] == "unavailable"
    assert feature["total_uses"] is None


def test_retired_reports_return_structured_410_without_session_reads(monkeypatch):
    client, repository = report_app(monkeypatch, {"permission": "Admin"})
    for path in [
        "/analytics/sessions",
        "/analytics/users/user-1/sessions",
        "/analytics/users/user-1/session-summary",
        "/analytics/users/user-1/session-analytics",
        "/analytics/users/user-1/detailed-sessions",
    ]:
        response = client.get(path)
        assert response.status_code == 410
        assert response.json()["error"]["action"] == "refresh_client"
    repository.rows.assert_not_called()


def test_activity_cursor_and_query_are_bounded(monkeypatch):
    client, repository = report_app(monkeypatch, {"permission": "Admin"})
    assert client.get("/analytics/activity?cursor=bad").status_code == 422
    assert client.get("/analytics/activity?limit=201").status_code == 422
    assert client.get("/analytics/adoption?feature=heartbeat").status_code == 422
    assert client.get("/analytics/adoption?start_date=2000-01-01").status_code == 422
    assert client.get("/analytics/activity?limit=10").status_code == 200
    assert repository.rows.call_args.kwargs["limit"] == 11


def test_moderator_retains_existing_administrator_history_access(monkeypatch):
    client, repository = report_app(monkeypatch, {"permission": "Moderator"})
    assert client.get("/analytics/activity").status_code == 200
    assert repository.rows.call_args.kwargs["business_units"] is None


def test_retired_report_still_requires_authentication():
    from fastapi import HTTPException

    app = FastAPI()
    app.include_router(analytics.router)

    async def unauthorized():
        raise HTTPException(401, "Sign in")

    app.dependency_overrides[require_admin] = unauthorized
    app.dependency_overrides[standard_rate_limit] = lambda: None
    assert TestClient(app).get("/analytics/sessions").status_code == 401


def test_admin_activity_paginates_and_only_resolves_visible_actors(monkeypatch):
    client, repository = report_app(monkeypatch, {"permission": "Admin"})
    timestamp = datetime.now(UTC).isoformat()
    visible_user, next_user = str(uuid.uuid4()), str(uuid.uuid4())

    def row(user):
        identifier = str(uuid.uuid4())
        return {
            "feature": "analysis_edit",
            "stage": "succeeded",
            "event_id": identifier,
            "action_id": str(uuid.uuid4()),
            "user_id": user,
            "timestamp": timestamp,
            "sort_key": f"{timestamp}|{identifier}",
            "kind": "event",
            "business_unit_ids": ["unit-a"],
        }

    rows = [row(visible_user), row(next_user)]
    repository.rows.return_value = rows
    repository.actor_names.return_value = {visible_user: "Canonical user"}
    response = client.get("/analytics/activity?limit=1").json()
    assert len(response["events"]) == 1
    assert response["actor_names"] == {visible_user: "Canonical user"}
    assert "sort_key" not in response["events"][0]
    assert "business_unit_ids" not in response["events"][0]
    repository.actor_names.assert_awaited_once_with([visible_user])
    assert urlsafe_b64decode(response["next_cursor"]).decode() == rows[0]["sort_key"]
    client.get(f"/analytics/activity?limit=1&cursor={response['next_cursor']}")
    assert repository.rows.call_args.kwargs["before"] == rows[0]["sort_key"]
