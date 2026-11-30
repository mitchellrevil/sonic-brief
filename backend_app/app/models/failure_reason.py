"""Safe, public failure explanations; unknown failures require investigation."""


SUBMISSION_UNCONFIRMED = {
    "code": "submission_unconfirmed",
    "retryable": False,
    "reason": "The transcription submission could not be confirmed.",
    "next_action": "Contact support with the job ID to check the existing Speech request.",
}


def explain_failure(error):
    message = str(error).lower()
    if isinstance(error, (TimeoutError, ConnectionError)):
        message = "connection timeout"
    status = getattr(error, "status_code", None)
    if "speech processing deadline exceeded" in message:
        return dict(code="speech_deadline", reason="Speech did not finish within the processing window.",
                    retryable=False, next_action="Contact support with the job ID to check the existing transcription.")
    if "without any recognized text" in message:
        return dict(
            code="no_speech",
            reason="No recognisable speech was found in the recording.",
            retryable=False,
            next_action="Check that speech is audible and upload a usable recording as a new job.",
        )
    if "no readable text" in message or "empty" in message:
        return dict(
            code="no_text",
            reason="The document contains no readable text.",
            retryable=False,
            next_action="Export a text-readable document or use OCR for a scanned PDF, then upload it as a new job.",
        )
    if "encrypted" in message or "password" in message:
        return dict(
            code="encrypted",
            reason="The document is password-protected or encrypted.",
            retryable=False,
            next_action="Remove password protection and upload the document as a new job.",
        )
    if "analysis source references were incomplete" in message:
        return dict(
            code="analysis_references",
            reason="The analysis did not include all required source references or a conflict check.",
            retryable=True,
            next_action="Retry the analysis once.",
        )
    if "too large" in message or "maximum size" in message or status == 413:
        return dict(
            code="source_too_large",
            reason="The file or extracted text exceeds the document limit.",
            retryable=False,
            next_action="Reduce or split the file and upload it as a new job. Each file must meet the upload size limit.",
        )
    if status == 404 or any(
        s in message for s in ("not found", "blobnotfound", "expired", "deleted")
    ):
        return dict(
            code="source_missing",
            reason="The source file is no longer available.",
            retryable=False,
            next_action="Upload the original file as a new job.",
        )
    if any(
        s in message
        for s in (
            "without any recognized text",
            "no readable text",
            "empty",
            "encrypted",
            "password",
            "invalid",
            "unsupported",
            "too large",
            "maximum size",
            "does not match",
            "corrupt",
        )
    ) or status in (400, 413, 415, 422):
        return dict(
            code="invalid_source",
            reason="The file could not be read or is not supported.",
            retryable=False,
            next_action="Check the file, remove password protection, or export a readable PDF, DOCX or TXT and upload it again.",
        )
    if status in (401, 403) or any(
        s in message
        for s in (
            "permission",
            "forbidden",
            "no prompts",
            "not installed",
            "configuration",
        )
    ):
        return dict(
            code="configuration",
            reason="The service cannot access the file or selected template.",
            retryable=False,
            next_action="Contact support with the job ID before trying again.",
        )
    if status in (408, 429, 500, 502, 503, 504) or any(
        s in message
        for s in (
            "timeout",
            "timed out",
            "temporarily",
            "throttl",
            "connection",
            "service unavailable",
            "serviceunavailable",
            "internalservererror",
            "toomanyrequests",
            "rate limit",
        )
    ):
        return dict(
            code="temporary",
            reason="A temporary connection or service problem interrupted the operation.",
            retryable=True,
            next_action="Retry once when the service or connection is available.",
        )
    return dict(
        code="unknown",
        reason="The operation could not be completed.",
        retryable=False,
        next_action="Contact support with the job ID so the cause can be checked.",
    )


def retry_available(failure, count):
    return bool(failure and failure.get("retryable") and count == 0)
