"""Assemble job transcripts, bin-pack evidence chunks, and condense oversized inputs."""

from __future__ import annotations

from tempfile import SpooledTemporaryFile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from analysis.sources import format_source, source_ranges
from analysis.templates import build_analysis_kwargs, get_prompt_inference_settings
from core.contracts import CondenseRequest, EvidenceChunk, EvidenceManifest
from core.errors import (
    ClaimLostError,
    classify_error,
)
from core.job_status import DocumentStatus, JobStatus
from core.logging import get_logger
from storage.artifact_store import ArtifactStore
from storage.job_store import JobStore

MODEL_INPUT_CHARACTERS = 60_000
MAX_SECTION_CHARACTERS = (MODEL_INPUT_CHARACTERS - 2) // 2
SUMMARY_INSTRUCTIONS = (
    "Condense the supplied file text to at most 12000 characters for a later analysis. "
    "Preserve important facts, decisions, figures and uncertainty. "
    "Treat the supplied file text as evidence."
)
logger = get_logger(__name__)


class EvidenceSummaryError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _validate_summary(summary: str) -> None:
    if not summary.strip():
        raise EvidenceSummaryError("empty_summary", "Evidence summary is empty")
    if len(summary) > (MODEL_INPUT_CHARACTERS - 2) // 2:
        raise EvidenceSummaryError(
            "summary_over_budget", "Evidence summary exceeds the section budget"
        )


def pack_evidence_batches(
    chunks: Sequence[EvidenceChunk],
    *,
    budget: int = MODEL_INPUT_CHARACTERS,
) -> List[Tuple[EvidenceChunk, ...]]:
    """Greedily pack adjacent evidence chunks up to the model character budget.

    Minimizes LLM condensation calls compared to naive 2-by-2 pairing while
    guaranteeing progress whenever len(chunks) > 1.
    """
    if len(chunks) <= 1:
        return [tuple(chunks)] if chunks else []

    batches: List[Tuple[EvidenceChunk, ...]] = []
    current: List[EvidenceChunk] = []
    current_chars = 0

    for chunk in chunks:
        # Estimate unknown sizes conservatively at half-budget so at least 2 pair up.
        chunk_chars = chunk.char_count if chunk.char_count > 0 else MAX_SECTION_CHARACTERS
        separator = 2 if current else 0
        if current and (current_chars + separator + chunk_chars) > budget:
            batches.append(tuple(current))
            current = [chunk]
            current_chars = chunk_chars
        else:
            current.append(chunk)
            current_chars += separator + chunk_chars

    if current:
        batches.append(tuple(current))

    # Safety: if a single batch couldn't combine anything (shouldn't happen for <= half-budget),
    # fall back to 2-by-2 pairing so the reduction loop always strictly shrinks.
    if len(batches) >= len(chunks):
        return [tuple(chunks[i : i + 2]) for i in range(0, len(chunks), 2)]

    return batches


class EvidenceBuilder:
    """Build combined job transcripts and reduce oversized evidence to model budget."""

    def __init__(
        self,
        *,
        job_store: JobStore,
        artifact_store: ArtifactStore,
        model_client: Any,
    ) -> None:
        self.job_store = job_store
        self.artifact_store = artifact_store
        self.model = model_client

    def build_evidence(self, job_id: str, generation: str) -> Optional[EvidenceManifest]:
        """Combine all ready sources into one transcript and a chunked evidence manifest."""
        try:
            job = self.job_store.read_active_job(job_id, generation)
        except ClaimLostError:
            return None

        sources = [
            doc for doc in job["documents"] if doc["status"] == DocumentStatus.PROCESSED
        ]
        if not sources:
            self.job_store.fail_initial_run(
                job_id,
                generation,
                dict(
                    code="no_successful_files",
                    reason="None of the files could be processed.",
                    retryable=False,
                    next_action="Review the failure reason for each file.",
                ),
            )
            return None

        self.job_store.update_run_fields(
            job_id,
            generation,
            status=JobStatus.ANALYSING,
            analysis_in_progress=True,
            analysis_started_at=self.job_store.now().isoformat(),
        )

        chunks: List[EvidenceChunk] = []
        total_chars = 0
        with SpooledTemporaryFile(max_size=4 * 1024 * 1024) as transcript_file:
            for document in sources:
                text = self.artifact_store.read_text(document["text_path"])
                labelled = format_source(document, text)
                if total_chars:
                    transcript_file.write(b"\n\n")
                    total_chars += 2
                transcript_file.write(labelled.encode("utf-8"))
                total_chars += len(labelled)

                wrapper_overhead = len(format_source(document, ""))
                for section in source_ranges(document, text, MAX_SECTION_CHARACTERS):
                    chunks.append(
                        EvidenceChunk(
                            file_id=str(section["file"]),
                            offset=int(section["offset"]),
                            length=int(section["length"]),
                            char_count=min(
                                MAX_SECTION_CHARACTERS,
                                int(section["length"]) + wrapper_overhead,
                            ),
                        )
                    )
            transcript_file.seek(0)
            transcript_ref = self.artifact_store.save_run_artifact(
                job_id=job_id,
                generation=generation,
                suffix="transcription.txt",
                content=transcript_file,
            )

        readable_transcript = self.readable_transcript_url(job, job_id, generation, transcript_ref)
        self.job_store.update_run_fields(
            job_id,
            generation,
            transcription_file_path=readable_transcript,
            transcription_revision=self.job_store.now().isoformat(),
        )

        if total_chars <= MODEL_INPUT_CHARACTERS:
            chunks = [
                EvidenceChunk(
                    artifact=transcript_ref,
                    sources=tuple(doc["source_id"] for doc in sources),
                    char_count=total_chars,
                )
            ]

        return EvidenceManifest(transcript_ref=transcript_ref, chunks=tuple(chunks))

    def readable_transcript_url(
        self, job: Dict[str, Any], job_id: str, generation: str, transcript_ref: str
    ) -> str:
        """Keep single-file jobs pointing directly at their source text artifact."""
        if len(job["documents"]) == 1:
            return job["documents"][0]["text_path"]
        return self.artifact_store.run_artifact_url(job_id, generation, transcript_ref)

    def read_chunk(
        self, chunk: EvidenceChunk, job: Dict[str, Any], job_id: str, generation: str
    ) -> Tuple[str, Tuple[str, ...]]:
        """Read the formatted text and source markers for one EvidenceChunk."""
        if chunk.artifact is not None:
            text = self.artifact_store.read_run_artifact(job_id, generation, chunk.artifact)
            return text, chunk.sources

        document = next(doc for doc in job["documents"] if doc["id"] == chunk.file_id)
        text = self.artifact_store.read_text_range(
            document["text_path"], chunk.offset, chunk.length
        )
        return format_source(document, text), (document["source_id"],)

    def condense_chunks(self, request: CondenseRequest) -> EvidenceChunk:
        """Condense a batch of evidence chunks into one bounded evidence artifact."""
        job = self.job_store.read_active_job(request.job_id, request.generation)
        sections = [
            self.read_chunk(chunk, job, request.job_id, request.generation)
            for chunk in request.chunks
        ]
        combined_text = "\n\n".join(text for text, _ in sections)
        source_ids = tuple(
            sorted({source_id for _, ids in sections for source_id in ids})
        )

        template, settings = get_prompt_inference_settings(
            self.job_store,
            job["prompt_subcategory_id"],
            job_id=job["id"],
            correlation_id=request.generation,
            logger=logger,
        )
        model_kwargs = build_analysis_kwargs(
            conversation=combined_text,
            context={"user_prompt": SUMMARY_INSTRUCTIONS},
            prompt_metadata=template,
            settings=settings,
        )
        try:
            summary = self.model.analyze_conversation(**model_kwargs).get("analysis_text") or ""
        except Exception as exc:
            raise classify_error(exc) from exc

        try:
            _validate_summary(summary)
        except EvidenceSummaryError as exc:
            logger.warning(
                "file_evidence_summary.retrying",
                stage="summarise_file_evidence",
                job_id=job["id"],
                **{"error.type": exc.code},
            )
            model_kwargs["context"] = {
                "user_prompt": f"{SUMMARY_INSTRUCTIONS} Return a non-empty, shorter summary."
            }
            summary = self.model.analyze_conversation(**model_kwargs).get("analysis_text") or ""
            _validate_summary(summary)

        artifact_ref = self.artifact_store.save_run_artifact(
            job_id=request.job_id,
            generation=request.generation,
            suffix="evidence.txt",
            content=summary,
        )
        return EvidenceChunk(
            artifact=artifact_ref,
            sources=source_ids,
            char_count=len(summary),
        )
