"""Unified blob artifact persistence with safe orphan cleanup.

Replaces three divergent artifact-saving implementations with one contract:
1. Validate recording container URLs before reading or writing.
2. Register the destination path on the Cosmos job BEFORE uploading bytes.
3. Re-verify ownership after upload; delete the orphan blob if ownership was lost.
"""

from __future__ import annotations

import os
import re
import uuid
from datetime import UTC, datetime
from typing import Any, Optional, Union
from urllib.parse import quote, urlparse

from blob_files import BlobFiles, is_recording_blob_url
from core.errors import ClaimLostError, PermanentPipelineError, TransientPipelineError, explain_failure
from transcripts.documents import SYSTEM_GENERATED_TAG

OPAQUE_ARTIFACT_PATTERN = re.compile(
    r"[0-9a-f]{32}___SYS___(transcription\.txt|evidence\.txt|analysis\.md)"
)


def strip_container_path(blob_url: str) -> str:
    """Strip scheme, host, and container prefix from a blob URL."""
    parsed = urlparse(blob_url)
    path = parsed.path.lstrip("/")
    parts = path.split("/", 1)
    return parts[1] if len(parts) == 2 else parts[0]


def build_reanalysis_blob_name(
    source_blob_url: str,
    *,
    operation_id: Optional[str] = None,
    suffix: str = ".md",
) -> str:
    """Build a deterministic, idempotent blob path for reanalysis artifacts."""
    relative_path = strip_container_path(source_blob_url)
    folder, filename = os.path.split(relative_path)
    base = os.path.splitext(filename)[0]
    if operation_id:
        timestamp = "operation"
        token = operation_id.replace("-", "")[:16]
    else:
        timestamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        token = uuid.uuid4().hex[:8]
    new_filename = f"{base}{SYSTEM_GENERATED_TAG}_reprocess_{timestamp}_{token}{suffix}"
    return f"{folder}/{new_filename}" if folder else new_filename


class ArtifactStore:
    """Own worker-generated blob naming, upload safety, and validated reads."""

    def __init__(self, config: Any, blobs: BlobFiles, job_store: Any) -> None:
        self.config = config
        self.blobs = blobs
        self.job_store = job_store

    def validate_recording_url(self, blob_url: str, *, label: str = "source reference") -> None:
        if not is_recording_blob_url(blob_url, self.config):
            raise PermanentPipelineError(
                explain_failure(f"Invalid {label}"),
                message=f"Invalid {label}",
            )

    def run_blob_name(self, job_id: str, generation: str, reference: str) -> str:
        """Resolve an opaque workflow artifact reference to a blob path."""
        if not OPAQUE_ARTIFACT_PATTERN.fullmatch(reference):
            raise ValueError("Invalid workflow artifact")
        return f"{job_id}/{generation}/{reference}"

    def run_artifact_url(self, job_id: str, generation: str, reference: str) -> str:
        """Build the full container URL for an opaque run artifact reference."""
        name = quote(self.run_blob_name(job_id, generation, reference), safe="/")
        return f"{self.config.storage_account_url}/{self.config.storage_recordings_container}/{name}"

    def save_source_artifact(
        self,
        *,
        job_id: str,
        generation: str,
        source_id: str,
        claim_token: str,
        suffix: str,
        text: str,
    ) -> str:
        """Register, upload, and claim-verify an artifact belonging to one source."""
        blob_name = f"{job_id}/{source_id}_{generation}_{claim_token}___SYS___{suffix}"
        blob_url = (
            f"{self.config.storage_account_url}/"
            f"{self.config.storage_recordings_container}/{quote(blob_name, safe='/')}"
        )
        self.job_store.register_source_artifact(
            job_id, generation, source_id, claim_token, blob_url
        )
        self.blobs.upload_text(
            container_name=self.config.storage_recordings_container,
            blob_name=blob_name,
            text_content=text,
        )
        try:
            self.job_store.ensure_source_claim(job_id, generation, source_id, claim_token)
        except ClaimLostError:
            self.blobs.delete_candidate(blob_url)
            raise
        return blob_url

    def save_run_artifact(
        self,
        *,
        job_id: str,
        generation: str,
        suffix: str,
        content: Union[str, Any],
    ) -> str:
        """Register, upload, and verify a run-level artifact; return opaque reference."""
        reference = f"{uuid.uuid4().hex}___SYS___{suffix}"
        url = self.run_artifact_url(job_id, generation, reference)
        self.job_store.register_job_artifact(job_id, generation, url)
        blob_name = self.run_blob_name(job_id, generation, reference)
        container = self.config.storage_recordings_container
        if isinstance(content, str):
            self.blobs.upload_text(container, blob_name, content)
        else:
            self.blobs.upload_stream(container, blob_name, content)
        try:
            self.job_store.read_active_job(job_id, generation)
        except ClaimLostError:
            self.blobs.delete_candidate(url)
            raise
        return reference

    def save_reanalysis_text(
        self,
        *,
        source_file_path: str,
        operation_id: Optional[str],
        content: str,
        is_transcript: bool = False,
    ) -> str:
        """Upload a deterministic reanalysis brief or enriched transcript blob."""
        suffix = "_transcript.txt" if is_transcript else ".md"
        blob_name = build_reanalysis_blob_name(
            source_file_path,
            operation_id=operation_id,
            suffix=suffix,
        )
        return self.blobs.upload_text(
            self.config.storage_recordings_container,
            blob_name,
            content,
        )

    def read_text(self, blob_url: str, *, validate_container: bool = True) -> str:
        """Download text from a recording blob URL, ensuring non-empty content."""
        if validate_container:
            self.validate_recording_url(blob_url, label="saved evidence location")
        text = self.blobs.download_text_from_blob(blob_url)
        if not text:
            raise TransientPipelineError(
                explain_failure("Saved text is temporarily unavailable"),
                message="Saved text is temporarily unavailable",
            )
        return text

    def read_run_artifact(self, job_id: str, generation: str, reference: str) -> str:
        """Download text for an opaque run-level artifact reference."""
        return self.read_text(self.run_artifact_url(job_id, generation, reference))

    def read_text_range(self, blob_url: str, offset: int, length: int) -> str:
        """Download a validated UTF-8 byte range from a recording blob."""
        self.validate_recording_url(blob_url, label="saved evidence location")
        return self.blobs.read_text_range(blob_url, offset, length)
