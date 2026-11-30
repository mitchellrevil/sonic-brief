from typing import Annotated, Any, Dict, Optional
from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from ....deps import get_prompt_catalog
from ....services.uploads.upload_workflow_service import validate_prompt_template_usage
from ....services.jobs.document_job_service import DocumentJobService


from ....core.auth import get_current_user
from ....core.rate_limit import standard_rate_limit, upload_limit
from ....deps import (
    get_job_management_service,
    get_job_permissions,
    get_job_service,
    get_job_upload_service,
    get_storage_service,
)
from ....schemas.jobs import (
    AnalysisDocumentUpdateRequest,
    JobUpdateRequest,
    SpeakerNamesUpdateRequest,
    TeamsImportSummary,
)
from ....schemas.uploads import RecordingConsentEvidenceRequest
from ....services.jobs.job_service import JobService
from ....services.jobs.job_permissions import JobPermissions
from ....services.jobs.job_management_service import JobManagementService
from ....services.jobs.job_route_workflow_service import JobRouteWorkflowService
from ....services.jobs.job_upload_service import JobUploadService
from ....services.interfaces import StorageServiceInterface

router = APIRouter(
    prefix="", tags=["jobs"], dependencies=[Depends(standard_rate_limit)]
)


@router.get("/jobs")
async def get_jobs(
    job_id: Optional[str] = Query(None),
    search: Optional[str] = Query(None, max_length=200),
    status: Optional[str] = Query(None),
    created_at_start: Optional[str] = Query(
        None,
        description="Filter jobs with created_at on or after this date (YYYY-MM-DD or ISO string)",
    ),
    created_at_end: Optional[str] = Query(
        None,
        description="Filter jobs with created_at on or before this date (YYYY-MM-DD or ISO string)",
    ),
    limit: int = Query(12, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
) -> Dict[str, Any]:
    return await JobRouteWorkflowService(job_service=job_svc).list_jobs(
        current_user=current_user,
        job_id=job_id,
        search=search,
        status=status,
        created_at_start=created_at_start,
        created_at_end=created_at_end,
        limit=limit,
        offset=offset,
    )


@router.get("/jobs/teams-imports", response_model=list[TeamsImportSummary])
async def get_teams_imports(
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
) -> list[Dict[str, Any]]:
    return await job_svc.get_teams_import_summaries(current_user)


@router.get("/jobs/{job_id}")
async def get_job_by_id(
    job_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
) -> Dict[str, Any]:
    return await JobRouteWorkflowService(job_service=job_svc).get_job_by_id(
        job_id=job_id,
        current_user=current_user,
    )


@router.get("/jobs/{job_id}/transcription")
async def get_job_transcription(
    job_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
    storage_service: StorageServiceInterface = Depends(get_storage_service),
    document_id: str | None = None,
):
    text = await JobRouteWorkflowService(
        job_service=job_svc,
        storage_service=storage_service,
    ).get_transcription_text(
        job_id=job_id,
        current_user=current_user,
        document_id=document_id,
    )

    def stream_text():
        yield text.encode("utf-8")

    media_type = (
        "text/vtt" if text.lstrip("\ufeff").startswith("WEBVTT") else "text/plain"
    )
    return StreamingResponse(stream_text(), media_type=media_type)


@router.get("/jobs/{job_id}/analysis-document")
async def get_job_analysis_document(
    job_id: str,
    analysis_file_path: Optional[str] = Query(None),
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
    storage_service: StorageServiceInterface = Depends(get_storage_service),
):
    document = await JobRouteWorkflowService(
        job_service=job_svc,
        storage_service=storage_service,
    ).get_analysis_document(
        job_id=job_id,
        current_user=current_user,
        analysis_file_path=analysis_file_path,
    )
    filename = document["filename"].replace('"', "")
    return StreamingResponse(
        iter([document["content"]]),
        media_type=document["media_type"],
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.put("/jobs/{job_id}/analysis-document")
async def update_job_analysis_document(
    job_id: str,
    update_request: AnalysisDocumentUpdateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
    storage_service: StorageServiceInterface = Depends(get_storage_service),
):
    return await JobRouteWorkflowService(
        job_service=job_svc,
        storage_service=storage_service,
    ).update_analysis_document(
        job_id=job_id,
        markdown_content=update_request.markdown_content,
        analysis_file_path=update_request.analysis_file_path,
        current_user=current_user,
    )


@router.patch("/jobs/{job_id}/transcription/speakers")
async def update_job_transcription_speakers(
    job_id: str,
    update_request: SpeakerNamesUpdateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
):
    return await JobRouteWorkflowService(
        job_service=job_svc
    ).update_transcription_speaker_names(
        job_id=job_id,
        speaker_names=update_request.speaker_names,
        current_user=current_user,
    )


@router.post("/jobs", dependencies=[Depends(upload_limit)])
async def create_job(
    file: UploadFile = File(...),
    prompt_category_id: Optional[str] = Form(None),
    prompt_subcategory_id: Optional[str] = Form(None),
    pre_session_form_data: Optional[str] = Form(None),
    recording_consent: Optional[str] = Form(None),
    teams_event_id: Annotated[
        Optional[str], Form(min_length=1, max_length=2048)
    ] = None,
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_upload_service: JobUploadService = Depends(get_job_upload_service),
):
    created_job = await job_upload_service.create_job_from_upload(
        file=file,
        current_user=current_user,
        prompt_category_id=prompt_category_id,
        prompt_subcategory_id=prompt_subcategory_id,
        pre_session_form_data=pre_session_form_data,
        teams_event_id=teams_event_id,
        recording_consent=(
            RecordingConsentEvidenceRequest.model_validate_json(
                recording_consent
            ).model_dump(mode="json")
            if recording_consent
            else None
        ),
    )
    return JSONResponse(
        status_code=201,
        content=created_job,
        headers={"Location": f"/api/v1/jobs/{created_job['id']}"},
    )


@router.patch("/jobs/{job_id}")
async def update_job(
    job_id: str,
    update_request: JobUpdateRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
    job_svc: JobService = Depends(get_job_service),
):
    return await JobRouteWorkflowService(job_service=job_svc).update_job_display_name(
        job_id=job_id,
        display_name=update_request.displayname,
        current_user=current_user,
    )


@router.delete("/jobs/{job_id}")
async def delete_job(
    job_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    management_service: JobManagementService = Depends(get_job_management_service),
    job_permissions: JobPermissions = Depends(get_job_permissions),
):
    return await JobRouteWorkflowService(
        management_service=management_service,
        job_permissions=job_permissions,
    ).soft_delete_job(job_id=job_id, current_user=current_user)


@router.post("/jobs/{job_id}/restore")
async def restore_job(
    job_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
    management_service: JobManagementService = Depends(get_job_management_service),
    job_permissions: JobPermissions = Depends(get_job_permissions),
):
    return await JobRouteWorkflowService(
        management_service=management_service,
        job_permissions=job_permissions,
    ).restore_job(job_id=job_id, current_user=current_user)


# Document uploads remain a draft until the owner explicitly starts processing.


class DocumentJobRequest(BaseModel):
    filenames: list[Annotated[str, Field(min_length=1, max_length=255)]] = Field(
        min_length=1, max_length=10
    )
    file_sizes: list[Annotated[int, Field(ge=0)]] | None = Field(
        default=None, max_length=10
    )
    prompt_category_id: str
    prompt_subcategory_id: str
    pre_session_form_data: dict[str, Any] = Field(default_factory=dict)


@router.post("/document-jobs", dependencies=[Depends(upload_limit)])
async def create_document_job(
    payload: DocumentJobRequest,
    current_user=Depends(get_current_user),
    job_svc=Depends(get_job_service),
    catalog=Depends(get_prompt_catalog),
):
    await validate_prompt_template_usage(
        prompt_catalog=catalog,
        current_user=current_user,
        prompt_subcategory_id=payload.prompt_subcategory_id,
        prompt_category_id=payload.prompt_category_id,
    )
    return await DocumentJobService(job_svc).create(
        current_user,
        payload.filenames,
        payload.model_dump(exclude={"filenames", "file_sizes"}),
        payload.file_sizes,
    )


@router.delete("/jobs/{job_id}/documents/{document_id}")
async def remove_job_document(
    job_id: str,
    document_id: str,
    current_user=Depends(get_current_user),
    job_svc=Depends(get_job_service),
):
    return await DocumentJobService(job_svc).remove(job_id, document_id, current_user)


@router.post("/jobs/{job_id}/start")
async def start_document_job(
    job_id: str,
    current_user=Depends(get_current_user),
    job_svc=Depends(get_job_service),
    catalog=Depends(get_prompt_catalog),
):
    workflow = DocumentJobService(job_svc)
    job = await workflow.owned_job(job_id, current_user)
    await validate_prompt_template_usage(
        prompt_catalog=catalog,
        current_user=current_user,
        prompt_subcategory_id=job.get("prompt_subcategory_id"),
        prompt_category_id=job.get("prompt_category_id"),
    )
    return await workflow.start(job_id, current_user)


@router.post("/jobs/{job_id}/retry")
async def retry_failed_job(
    job_id: str,
    document_id: str | None = Query(None),
    current_user=Depends(get_current_user),
    job_svc=Depends(get_job_service),
    catalog=Depends(get_prompt_catalog),
):
    workflow = DocumentJobService(job_svc)
    job = await workflow.owned_job(job_id, current_user)
    await validate_prompt_template_usage(
        prompt_catalog=catalog,
        current_user=current_user,
        prompt_subcategory_id=job.get("prompt_subcategory_id"),
        prompt_category_id=job.get("prompt_category_id"),
    )
    return await workflow.retry(job_id, current_user, document_id)
