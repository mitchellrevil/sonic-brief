from typing import Annotated, Any, Optional

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import JSONResponse

from ....core.auth import get_current_user
from ....core.rate_limit import upload_limit
from ....deps import get_upload_workflow_service
from ....schemas.uploads import AttachmentUploadCompleteRequest, RecordingConsentEvidenceRequest, UploadCompleteRequest, UploadTokenRequest, UploadRenewalRequest
from ....services.uploads.upload_workflow_service import UploadWorkflowService


router = APIRouter(prefix="/upload", tags=["upload"], dependencies=[Depends(upload_limit)])


def _created_job_response(created_job: dict[str, Any]) -> JSONResponse:
    return JSONResponse(
        status_code=201,
        content=created_job,
        headers={"Location": f"/api/v1/jobs/{created_job['id']}"},
    )


@router.post("/request-token")
async def request_upload_token(
    body: UploadTokenRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    upload_workflow: UploadWorkflowService = Depends(get_upload_workflow_service),
) -> dict[str, Any]:
    return await upload_workflow.request_upload_token(
        filename=body.filename,
        file_size=body.file_size,
        current_user=current_user,
        **({"action_id": body.action_id} if body.action_id else {}),
    )


@router.post("/renew-token")
async def renew_upload_token(
    body: UploadRenewalRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    upload_workflow: UploadWorkflowService = Depends(get_upload_workflow_service),
) -> dict[str, Any]:
    return await upload_workflow.renew_upload_token(
        upload_grant=body.upload_grant, action_id=body.action_id, current_user=current_user,
    )


@router.post("/complete")
async def complete_direct_upload(
    body: AttachmentUploadCompleteRequest | UploadCompleteRequest,
    current_user: dict[str, Any] = Depends(get_current_user),
    upload_workflow: UploadWorkflowService = Depends(get_upload_workflow_service),
):
    if isinstance(body, AttachmentUploadCompleteRequest):
        draft = await upload_workflow.complete_direct_upload(
            blob_url=body.blob_url,
            filename=body.attachment.filename,
            current_user=current_user,
            attachment=body.attachment,
        )
        return _created_job_response(draft)

    created_job = await upload_workflow.complete_direct_upload(
        blob_url=body.blob_url,
        filename=body.filename,
        current_user=current_user,
        prompt_category_id=body.prompt_category_id,
        prompt_subcategory_id=body.prompt_subcategory_id,
        pre_session_form_data=body.pre_session_form_data,
        audio_duration_seconds=body.audio_duration_seconds,
        audio_duration_minutes=body.audio_duration_minutes,
        recording_settings=body.recording_settings,
        teams_event_id=body.teams_event_id,
        recording_consent=(
            body.recording_consent.model_dump(mode="json")
            if body.recording_consent
            else None
        ),
    )
    return _created_job_response(created_job)


@router.post("/job")
async def upload_job_file(
    file: UploadFile = File(...),
    prompt_category_id: Optional[str] = Form(None),
    prompt_subcategory_id: Optional[str] = Form(None),
    pre_session_form_data: Optional[str] = Form(None),
    recording_consent: Optional[str] = Form(None),
    teams_event_id: Annotated[Optional[str], Form(min_length=1, max_length=2048)] = None,
    current_user: dict[str, Any] = Depends(get_current_user),
    upload_workflow: UploadWorkflowService = Depends(get_upload_workflow_service),
):
    created_job = await upload_workflow.upload_job_file(
        file=file,
        current_user=current_user,
        prompt_category_id=prompt_category_id,
        prompt_subcategory_id=prompt_subcategory_id,
        pre_session_form_data=pre_session_form_data,
        teams_event_id=teams_event_id,
        recording_consent=(
            RecordingConsentEvidenceRequest.model_validate_json(recording_consent).model_dump(mode="json")
            if recording_consent
            else None
        ),
    )
    return _created_job_response(created_job)
