"""Record product usage when jobs reach their outcome."""

def emit_processing_outcome(job_record, job_id, stage):
    from core.telemetry import emit_feature, opaque_id

    metadata = job_record.get("telemetry_context")
    action_id = opaque_id(metadata.get("action_id")) if isinstance(metadata, dict) else None
    recovery = job_record.get("telemetry_recovery")
    if recovery:
        emit_feature(
            "reprocessing",
            stage,
            user_id=recovery.get("user_id"),
            action_id=action_id or recovery.get("operation_id"),
            operation_id=recovery.get("operation_id"),
            job_id=job_id,
            template_id=job_record.get("prompt_subcategory_id"),
            initiator="administrator_recovery",
            milestone="completed",
        )
    else:
        emit_feature(
            "processing",
            stage,
            user_id=job_record.get("user_id"),
            action_id=action_id or job_id,
            job_id=job_id,
            template_id=job_record.get("prompt_subcategory_id"),
            initiator="user",
            milestone="completed",
        )
