from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ....core.auth import (
    require_admin,
    require_editor,
    resolve_analytics_business_unit_scope,
)
from ....core.telemetry import FEATURES
from ....core.rate_limit import standard_rate_limit
from ....models.activity import ActivityResponse, AdoptionResponse, FeatureEvent
from ....models.permissions import PermissionLevel, has_permission_level
from ....repositories.activity import ActivityRepository
from ....services.analytics.activity_calculations import adoption_report
from ....services.analytics.activity_retention import monthly_retention

router = APIRouter(
    prefix="/analytics", tags=["activity"], dependencies=[Depends(standard_rate_limit)]
)


def report_window(start_date: date | None, end_date: date | None):
    end = end_date or datetime.now(ZoneInfo("Europe/London")).date()
    start = start_date or end - timedelta(days=29)
    today = datetime.now(ZoneInfo("Europe/London")).date()
    if start > end or start < today - timedelta(days=364) or end > today:
        raise HTTPException(
            422, "Choose an inclusive date window within retained history (365 days)."
        )
    return start, end


def feature_filter(feature: str | None):
    if feature is not None and feature not in FEATURES:
        raise HTTPException(422, "Unknown feature")
    return feature


@router.get("/adoption", response_model=AdoptionResponse)
async def get_adoption(
    request: Request,
    start_date: date | None = None,
    end_date: date | None = None,
    feature: str | None = None,
    business_unit_id: str | None = None,
    template_id: str | None = None,
    user_id: str | None = None,
    current_user: dict = Depends(require_admin),
):
    if user_id and not has_permission_level(
        current_user.get("permission", ""), PermissionLevel.ADMIN.value
    ):
        raise HTTPException(
            403, "Individual adoption history requires administrator permission."
        )
    start, end = report_window(start_date, end_date)
    scope = resolve_analytics_business_unit_scope(current_user, business_unit_id)
    repository = ActivityRepository(request.app.state.cosmos_service)
    rows = await repository.rows(
        kind="daily",
        start=start.isoformat(),
        end=end.isoformat(),
        feature=feature_filter(feature),
        business_units=scope,
        template_id=template_id,
        user_id=user_id,
    )
    unavailable = {"template_suggestion"}
    if not request.app.state.config.teams_recordings_enabled:
        unavailable.add("teams_import")
    return {
        "start_date": start,
        "end_date": end,
        "coverage": await repository.coverage(),
        **adoption_report(
            rows, [feature] if feature else sorted(FEATURES), unavailable
        ),
        **monthly_retention(rows, start, end),
    }


@router.get("/activity", response_model=ActivityResponse)
async def get_activity(
    request: Request,
    start_date: date | None = None,
    end_date: date | None = None,
    feature: str | None = None,
    business_unit_id: str | None = None,
    template_id: str | None = None,
    user_id: str | None = None,
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(require_editor),
):
    if not has_permission_level(
        current_user.get("permission", ""), PermissionLevel.ADMIN.value
    ):
        # Even unfiltered detail would disclose individual history.
        raise HTTPException(
            403, "Individual activity history requires administrator permission."
        )
    start, end = report_window(start_date, end_date)
    scope = resolve_analytics_business_unit_scope(current_user, business_unit_id)
    before = decode_activity_cursor(cursor)
    repository = ActivityRepository(request.app.state.cosmos_service)
    rows = await repository.rows(
        kind="event",
        start=start.isoformat(),
        end=end.isoformat(),
        feature=feature_filter(feature),
        business_units=scope,
        template_id=template_id,
        user_id=user_id,
        before=before,
        limit=limit + 1,
    )
    visible_rows = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last_sort_key = visible_rows[-1]["sort_key"]
        next_cursor = urlsafe_b64encode(last_sort_key.encode()).decode()
    coverage = await repository.coverage()
    actor_names = {}
    if rows:
        actor_names = await repository.actor_names(
            [row["user_id"] for row in visible_rows]
        )
    fields = FeatureEvent.model_fields
    return {
        "coverage": coverage,
        "actor_names": actor_names,
        "events": [
            {key: value for key, value in row.items() if key in fields}
            for row in visible_rows
        ],
        "next_cursor": next_cursor,
    }


def decode_activity_cursor(cursor: str | None) -> str | None:
    """Decode the opaque ordering key, preserving the route's validation contract."""
    before = None
    if cursor:
        try:
            before = urlsafe_b64decode(cursor.encode()).decode()
            if len(before) > 150:
                raise ValueError("Invalid cursor")
            datetime.fromisoformat(before.split("|", 1)[0])
        except (ValueError, UnicodeError):
            raise HTTPException(422, "Invalid activity cursor")
    return before
