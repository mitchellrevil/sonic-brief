"""Analytics routes."""

from typing import Any, Optional

from fastapi import APIRouter, Depends, Query
from fastapi import Response
from ....core.rate_limit import standard_rate_limit
from fastapi.responses import FileResponse, StreamingResponse

from ....core.auth import require_admin, require_editor
from ....deps import (
    get_analytics_export_workflow_service,
    get_analytics_read_workflow_service,
)
from ....models.analytics_models import (
    UserAnalyticsResponse,
    UserMinutesResponse,
)
from ....services.analytics.analytics_export_workflow_service import (
    AnalyticsExportWorkflowService,
)
from ....services.analytics.analytics_read_workflow_service import (
    AnalyticsReadWorkflowService,
)

router = APIRouter(prefix="/analytics", dependencies=[Depends(standard_rate_limit)])


@router.get(
    "/users/{user_id}/analytics",
    response_model=UserAnalyticsResponse,
    tags=["user-analytics"],
)
async def get_user_analytics(
    user_id: str,
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(1000, ge=1, le=10000, description="Max records to return"),
    offset: int = Query(0, ge=0, description="Number of records to skip"),
    current_user: dict[str, Any] = Depends(require_admin),
    read_workflow: AnalyticsReadWorkflowService = Depends(
        get_analytics_read_workflow_service
    ),
) -> dict[str, Any]:
    return await read_workflow.get_user_analytics(
        user_id=user_id, days=days, limit=limit, offset=offset
    )


@router.get(
    "/users/{user_id}/minutes",
    response_model=UserMinutesResponse,
    tags=["user-analytics"],
)
async def get_user_minutes(
    user_id: str,
    days: int = Query(30, ge=1, le=365),
    current_user: dict[str, Any] = Depends(require_admin),
    read_workflow: AnalyticsReadWorkflowService = Depends(
        get_analytics_read_workflow_service
    ),
) -> dict[str, Any]:
    return await read_workflow.get_user_minutes(user_id=user_id, days=days)


@router.get("/system", tags=["user-analytics"])
async def get_system_analytics(
    days: int = Query(30, ge=1, le=365),
    business_unit_id: Optional[str] = Query(
        None,
        description="Filter by business unit (Admin only). Editors automatically filtered to their BU.",
    ),
    current_user: dict[str, Any] = Depends(require_editor),
    read_workflow: AnalyticsReadWorkflowService = Depends(
        get_analytics_read_workflow_service
    ),
) -> dict[str, Any]:
    return await read_workflow.get_system_analytics(
        days=days,
        business_unit_id=business_unit_id,
        current_user=current_user,
    )


@router.get("/system/export/prompts", tags=["user-analytics"])
async def export_system_prompts(
    days: int = Query(30, ge=1, le=365),
    business_unit_id: Optional[str] = Query(
        None,
        description="Filter by business unit (Admin only). Editors automatically filtered to their BU.",
    ),
    current_user: dict[str, Any] = Depends(require_editor),
    export_workflow: AnalyticsExportWorkflowService = Depends(
        get_analytics_export_workflow_service
    ),
) -> Response:
    return await export_workflow.export_system_prompts(
        days=days,
        business_unit_id=business_unit_id,
        current_user=current_user,
    )


@router.get("/export/system/csv", tags=["analytics.export"])
async def export_system_csv(
    days: int = Query(30, ge=1, le=365),
    business_unit_id: Optional[str] = Query(
        None,
        description="Filter by business unit (Admin only). Editors automatically filtered to their BU.",
    ),
    current_user: dict[str, Any] = Depends(require_editor),
    export_workflow: AnalyticsExportWorkflowService = Depends(
        get_analytics_export_workflow_service
    ),
) -> FileResponse:
    return await export_workflow.export_system_csv(
        days=days,
        business_unit_id=business_unit_id,
        current_user=current_user,
    )


@router.post("/export/users/{format}", tags=["analytics.export"])
async def export_users(
    format: str,
    export_request: Optional[dict] = None,
    current_user: dict[str, Any] = Depends(require_editor),
    export_workflow: AnalyticsExportWorkflowService = Depends(
        get_analytics_export_workflow_service
    ),
) -> StreamingResponse:
    return export_workflow.export_users(
        format=format,
        export_request=export_request,
        current_user=current_user,
    )


@router.get("/export/users/{user_id}/pdf", tags=["analytics.export"])
async def export_user_pdf(
    user_id: str,
    include_analytics: bool = Query(True),
    days: int = Query(30, ge=1, le=365),
    current_user: dict[str, Any] = Depends(require_editor),
    export_workflow: AnalyticsExportWorkflowService = Depends(
        get_analytics_export_workflow_service
    ),
) -> FileResponse:
    return await export_workflow.export_user_pdf(
        user_id=user_id,
        include_analytics=include_analytics,
        days=days,
        current_user=current_user,
    )


@router.get("/sessions", deprecated=True)
@router.get("/users/{user_id}/sessions", deprecated=True)
@router.get("/users/{user_id}/session-summary", deprecated=True)
@router.get("/users/{user_id}/session-analytics", deprecated=True)
@router.get("/users/{user_id}/detailed-sessions", deprecated=True)
async def retired_session_report(current_user: dict = Depends(require_admin)):
    from fastapi.responses import JSONResponse

    return JSONResponse(
        status_code=410,
        content={
            "error": {
                "code": "SESSION_REPORT_RETIRED",
                "message": "Session reports have been replaced by Activity. Refresh Sonic to load the current reports.",
                "replacement": "/api/v1/analytics/activity",
                "action": "refresh_client",
            }
        },
        headers={"Cache-Control": "no-store"},
    )
