"""Persist progress and exclusive activity claims for files in one processing run.

Cosmos conditional writes preserve sibling file updates. Every write checks the
job generation so an expired, deleted or superseded run cannot publish results.
"""

import logging
from contextlib import contextmanager
from threading import Event, Thread

import copy
import uuid
from datetime import UTC, datetime, timedelta


from jobs.job_records import ProcessingClaimLost
from core.failure_reason import SUBMISSION_UNCONFIRMED, explain_failure
from usage import emit_processing_outcome


MAX_CONCURRENT_UPDATE_ATTEMPTS = 8
FILE_CLAIM_DURATION = timedelta(minutes=15)


class CheckpointContention(RuntimeError):
    """Durable may redeliver this step after competing job updates."""


class FileProgress:
    """Own the job document writes used by file text preparation activities."""

    def __init__(self, cosmos, command, *, now=None):
        self.cosmos = cosmos
        self.command = command
        self.now = now or (lambda: datetime.now(UTC))

    def read_current_job(self):
        job = self.cosmos.get_job_by_id(self.command["job_id"])
        expiry = self.cosmos.parse_expiry(job.get("expires_at")) if job else None
        if (
            not job
            or job.get("deleted")
            or job.get("type") != "job"
            or job.get("status") in {"completed", "failed", "error"}
            or not self.command.get("generation")
            or job.get("document_draft")
            or job.get("processing_generation") != self.command.get("generation")
            or job.get("processing_finished_generation") == self.command["generation"]
            or (expiry and expiry <= self.now())
        ):
            raise ProcessingClaimLost("This batch is no longer current")
        return job

    def _update_current_job(self, mutate):
        for _ in range(MAX_CONCURRENT_UPDATE_ATTEMPTS):
            previous = self.read_current_job()
            job = copy.deepcopy(previous)
            result = mutate(job)
            if job == previous:
                return result
            job["updated_at"] = self.now().isoformat()
            if self.cosmos.replace_if_current(job) is not None:
                return result
        raise CheckpointContention("File progress changed too frequently")

    def get_file(self, job):
        return next(
            file
            for file in job["documents"]
            if file["id"] == self.command["document_id"]
        )

    def claim_file(self):
        token = str(uuid.uuid4())

        def reserve(job):
            file = self.get_file(job)
            if file["status"] not in {"uploaded", "processing"}:
                return None, None, file["status"]
            claim = file.get("activity_claim") or {}
            expiry = self.cosmos.parse_expiry(claim.get("expires_at"))
            if expiry and expiry > self.now():
                return None, None, "waiting"
            file["activity_claim"] = {
                "token": token,
                "expires_at": (self.now() + FILE_CLAIM_DURATION).isoformat(),
            }
            file["status"] = "processing"
            job["status"] = "transcribing"
            return token, copy.deepcopy(file), None

        return self._update_current_job(reserve)

    def _require_file_claim(
        self, job, token, *, error_message="Another activity owns this source"
    ):
        file = self.get_file(job)
        claim = file.get("activity_claim") or {}
        expiry = self.cosmos.parse_expiry(claim.get("expires_at"))
        if claim.get("token") != token or not expiry or expiry <= self.now():
            raise ProcessingClaimLost(error_message)
        return file

    @contextmanager
    def maintain_claim(self, token):
        stop = Event()

        def extend(job):
            file = self._require_file_claim(job, token)
            file["activity_claim"]["expires_at"] = (self.now() + FILE_CLAIM_DURATION).isoformat()

        def renew():
            while not stop.wait(FILE_CLAIM_DURATION.total_seconds() / 3):
                try:
                    self._update_current_job(extend)
                except ProcessingClaimLost:
                    return
                except Exception:
                    logging.getLogger(__name__).exception("File claim renewal failed")

        thread = Thread(target=renew, daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def release_file_claim(self, token, **updates):
        """Save this activity's progress and release its claim, even when waiting."""

        def release(job):
            file = self._require_file_claim(job, token)
            file.update(updates)
            file.pop("activity_claim", None)

        self._update_current_job(release)

    def ensure_file_claim(self, token):
        self._require_file_claim(self.read_current_job(), token)

    def save_file_checkpoint(self, token, **updates):
        """Save progress while keeping the claim for the rest of this activity."""

        def checkpoint(job):
            file = self._require_file_claim(job, token)
            file.update(updates)

        self._update_current_job(checkpoint)

    def register_text_artifact(self, token, text_path):
        """Register before upload so job deletion can find an interrupted write."""

        def register(job):
            self._require_file_claim(
                job, token, error_message="Source ownership changed"
            )
            paths = job.setdefault("processing_artifact_paths", [])
            if text_path not in paths:
                paths.append(text_path)

        self._update_current_job(register)

    @staticmethod
    def interruption_reason(file, exc):
        if file.get("speech_submission_started") and not (
            file.get("speech_job_id") or file.get("fast_result_path")
        ):
            return SUBMISSION_UNCONFIRMED.copy()
        return explain_failure(exc)

    def record_interruption(self):
        def settle(job):
            file = self.get_file(job)
            if file["status"] not in {"uploaded", "processing"}:
                return file["status"]
            expiry = self.cosmos.parse_expiry(
                (file.get("activity_claim") or {}).get("expires_at")
            )
            if expiry and expiry > self.now():
                return "waiting"
            file.update(status="processing_failed", failure=self.interruption_reason(file, TimeoutError()))
            file.pop("activity_claim", None)
            return "processing_failed"

        return self._update_current_job(settle)

    def files_to_prepare(self):
        return [
            file["id"]
            for file in self.read_current_job()["documents"]
            if file["status"] in {"uploaded", "processing"}
        ]

    def register_output(self, url):
        def register(job):
            paths = job.setdefault("processing_artifact_paths", [])
            if url not in paths:
                paths.append(url)

        self._update_current_job(register)

    def update_run(self, **changes):
        self._update_current_job(lambda job: job.update(changes))

    def publish_analysis(self, **changes):
        def publish(job):
            # Old analysis versions disappear from selection but stay discoverable for deletion.
            artifacts = job.setdefault("processing_artifact_paths", [])
            for old in [job, *(job.get("analysis_attempts") or [])]:
                path = old.get("analysis_file_path")
                if path and path not in artifacts:
                    artifacts.append(path)
            job.update(changes, processing_finished_generation=self.command["generation"])

        self._update_current_job(publish)

    def fail_run(self, failure):
        job = self.read_current_job()
        self.update_run(
            status="failed",
            processing_finished_generation=self.command["generation"],
            analysis_in_progress=False,
            failure=failure,
            error_message=failure["reason"],
        )
        emit_processing_outcome(job, job["id"], "failed")
