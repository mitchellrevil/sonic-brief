from .reprocess_queue import AzureStorageReprocessQueue


class AzureStorageProcessingQueue(AzureStorageReprocessQueue):
    """Publish accepted job IDs using the existing managed-identity transport."""

    queue_name = "recording-processing"


def processing_command(job):
    return {
        "schema_version": 1,
        "job_id": job["id"],
        "generation": job.get("processing_generation") or job["id"],
    }


def initialise_single_file_run(job, generation):
    """Persist the same source and run identity for recording and file submissions."""
    previous = (job.get("documents") or [{}])[0]
    job.update(
        processing_workflow="mixed_files_v1",
        processing_generation=generation,
        documents=[
            {
                "id": job["id"],
                "source_id": "D1",
                "file_name": job["file_name"],
                "file_path": job["file_path"],
                "file_size_bytes": job.get("file_size_bytes"),
                "audio_duration_minutes": job.get("audio_duration_minutes"),
                "status": "uploaded",
                "upload_retry_count": previous.get("upload_retry_count", 0),
                "processing_retry_count": previous.get(
                    "processing_retry_count", job.get("manual_retry_count", 0)
                ),
            }
        ],
    )
