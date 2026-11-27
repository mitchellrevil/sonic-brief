from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from urllib.parse import urlparse

from transcripts.documents import SYSTEM_GENERATED_TAG

def get_system_generated_tag() -> str:
    return SYSTEM_GENERATED_TAG


def strip_container_path(blob_url: str) -> str:
    parsed = urlparse(blob_url)
    path = parsed.path.lstrip("/")
    parts = path.split("/", 1)
    return parts[1] if len(parts) == 2 else parts[0]


def build_analysis_blob_name(blob_url: str, *, operation_id: str | None = None) -> str:
    relative_path = strip_container_path(blob_url)
    folder, filename = os.path.split(relative_path)
    base = os.path.splitext(filename)[0]
    tag = get_system_generated_tag()
    if operation_id:
        timestamp = "operation"
        suffix = operation_id.replace("-", "")[:16]
    else:
        timestamp = datetime.now(UTC).strftime("%Y%m%d%H%M%S")
        suffix = uuid.uuid4().hex[:8]
    new_filename = f"{base}{tag}_reprocess_{timestamp}_{suffix}.md"
    return f"{folder}/{new_filename}" if folder else new_filename


def build_reprocess_transcript_blob_name(blob_url: str, *, operation_id: str | None = None) -> str:
    """An enriched transcript belongs to this reprocess operation, not the source job."""
    analysis_name = build_analysis_blob_name(blob_url, operation_id=operation_id)
    return f"{os.path.splitext(analysis_name)[0]}_transcript.txt"
