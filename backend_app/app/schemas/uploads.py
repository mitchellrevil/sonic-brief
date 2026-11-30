from datetime import datetime
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field


class RecordingConsentEvidenceRequest(BaseModel):
    """Client acceptance facts; the accepting account comes from authentication."""

    accepted: Literal[True]
    policy_version: str = Field(..., min_length=1, max_length=128)
    accepted_at: datetime

    model_config = {"extra": "forbid"}


class UploadRenewalRequest(BaseModel):
    upload_grant: str = Field(..., min_length=1, max_length=8192)
    action_id: str = Field(..., min_length=1, max_length=128)


class UploadTokenRequest(BaseModel):
    action_id: Optional[str] = Field(None, min_length=1, max_length=128)
    filename: str = Field(..., min_length=1, max_length=512, description="Original filename including extension")
    content_type: Optional[str] = Field(None, description="MIME type of the file")
    file_size: Optional[int] = Field(None, ge=1, description="File size in bytes")


class UploadAttachmentTarget(BaseModel):
    job_id: str = Field(..., min_length=1, max_length=128)
    document_id: str = Field(..., min_length=1, max_length=128)
    filename: str = Field(..., min_length=1, max_length=512)
    retry: bool = False
    audio_duration_seconds: float | None = Field(None, gt=0, allow_inf_nan=False)


class AttachmentUploadCompleteRequest(BaseModel):
    blob_url: str
    attachment: UploadAttachmentTarget


class UploadCompleteRequest(BaseModel):
    blob_url: str = Field(..., description="The blob URL returned by request-token")
    filename: str = Field(..., min_length=1, max_length=512, description="Original filename")
    prompt_category_id: Optional[str] = None
    prompt_subcategory_id: Optional[str] = None
    pre_session_form_data: Optional[Dict[str, Any]] = None
    audio_duration_seconds: Optional[float] = None
    audio_duration_minutes: Optional[float] = None
    recording_settings: Optional[Dict[str, Any]] = None
    recording_consent: Optional[RecordingConsentEvidenceRequest] = None
    teams_event_id: Optional[str] = Field(None, min_length=1, max_length=2048)
