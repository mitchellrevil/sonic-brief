"""Typed, opaque JSON contracts for Durable orchestrations and activities.

Durable Functions persists every orchestration input and activity payload in
Azure Storage history. Keeping payloads strongly typed and restricted to IDs,
artifact references, and safe status codes prevents user content from ever
entering orchestration history.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple


class PipelineMode:
    """Execution mode for the unified RunJobPipeline orchestration."""

    INITIAL = "initial"
    REANALYSIS = "reanalysis"


class SourceOutcome:
    """Terminal or waiting status returned by ExtractSourceText."""

    READY = "ready"
    WAITING = "waiting"
    FAILED = "failed"
    CANCELLED = "cancelled"


class BriefOutcomeStatus:
    """Outcome status returned by GenerateJobBrief."""

    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class FailureScope:
    """Granularity of a failure recorded by RecordPipelineFailure."""

    SOURCE = "source"
    JOB = "job"
    REANALYSIS = "reanalysis"


@dataclass(frozen=True)
class ReanalysisOptions:
    """Parameters describing a queued reanalysis request."""

    operation_id: str
    correlation_id: str
    prompt_category_id: Optional[str] = None
    prompt_subcategory_id: Optional[str] = None
    instructions: Optional[str] = None
    create_new_job: bool = False
    user_id: Optional[str] = None
    user_email: Optional[str] = None
    displayname: Optional[str] = None
    initiator: str = "user"
    telemetry_context: Optional[Any] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "correlation_id": self.correlation_id,
            "prompt_category_id": self.prompt_category_id,
            "prompt_subcategory_id": self.prompt_subcategory_id,
            "instructions": self.instructions,
            "create_new_job": self.create_new_job,
            "user_id": self.user_id,
            "user_email": self.user_email,
            "displayname": self.displayname,
            "initiator": self.initiator,
            "telemetry_context": self.telemetry_context,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReanalysisOptions":
        instructions_raw = data.get("instructions")
        instructions = (
            instructions_raw.strip()
            if isinstance(instructions_raw, str) and instructions_raw.strip()
            else None
        )
        return cls(
            operation_id=str(data["operation_id"]),
            correlation_id=str(data.get("correlation_id") or data["operation_id"]),
            prompt_category_id=data.get("prompt_category_id"),
            prompt_subcategory_id=data.get("prompt_subcategory_id"),
            instructions=instructions,
            create_new_job=bool(data.get("create_new_job")),
            user_id=data.get("user_id"),
            user_email=data.get("user_email"),
            displayname=data.get("displayname"),
            initiator=str(data.get("initiator") or "user"),
            telemetry_context=data.get("telemetry_context"),
        )


@dataclass(frozen=True)
class JobPipelineInput:
    """Top-level input to RunJobPipeline (initial processing or reanalysis)."""

    mode: str
    job_id: str
    generation: str
    pending_source_ids: Tuple[str, ...] = ()
    reanalysis: Optional[ReanalysisOptions] = None
    max_active_sources: int = 2
    max_active_summaries: int = 2

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "mode": self.mode,
            "job_id": self.job_id,
            "generation": self.generation,
            "pending_source_ids": list(self.pending_source_ids),
            "max_active_sources": self.max_active_sources,
            "max_active_summaries": self.max_active_summaries,
        }
        if self.reanalysis is not None:
            payload["reanalysis"] = self.reanalysis.to_dict()
        return payload

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "JobPipelineInput":
        reanalysis_raw = data.get("reanalysis")
        return cls(
            mode=str(data.get("mode") or PipelineMode.INITIAL),
            job_id=str(data["job_id"]),
            generation=str(data["generation"]),
            pending_source_ids=tuple(data.get("pending_source_ids") or ()),
            reanalysis=(
                ReanalysisOptions.from_dict(reanalysis_raw)
                if isinstance(reanalysis_raw, dict)
                else None
            ),
            max_active_sources=max(1, int(data.get("max_active_sources", 2))),
            max_active_summaries=max(1, int(data.get("max_active_summaries", 2))),
        )


@dataclass(frozen=True)
class SourcePollInput:
    """Input to PollSourceExtraction and ExtractSourceText for one source."""

    job_id: str
    generation: str
    source_id: str
    poll_attempt: int = 0

    def next_attempt(self) -> "SourcePollInput":
        return SourcePollInput(
            job_id=self.job_id,
            generation=self.generation,
            source_id=self.source_id,
            poll_attempt=self.poll_attempt + 1,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "generation": self.generation,
            "source_id": self.source_id,
            "poll_attempt": self.poll_attempt,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SourcePollInput":
        return cls(
            job_id=str(data["job_id"]),
            generation=str(data["generation"]),
            source_id=str(data["source_id"]),
            poll_attempt=max(0, int(data.get("poll_attempt", 0))),
        )


@dataclass(frozen=True)
class SourceStepResult:
    """Outcome of a single ExtractSourceText attempt."""

    status: str
    failure: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"status": self.status}
        if self.failure is not None:
            payload["failure"] = self.failure
        return payload

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SourceStepResult":
        return cls(status=str(data["status"]), failure=data.get("failure"))


@dataclass(frozen=True)
class EvidenceChunk:
    """Opaque reference to either a whole evidence artifact or a source byte range."""

    artifact: Optional[str] = None
    sources: Tuple[str, ...] = ()
    file_id: Optional[str] = None
    offset: int = 0
    length: int = 0
    char_count: int = 0

    def to_dict(self) -> Dict[str, Any]:
        if self.artifact is not None:
            return {
                "artifact": self.artifact,
                "sources": list(self.sources),
                "char_count": self.char_count,
            }
        return {
            "file_id": self.file_id,
            "offset": self.offset,
            "length": self.length,
            "char_count": self.char_count,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvidenceChunk":
        if "artifact" in data and data["artifact"] is not None:
            return cls(
                artifact=str(data["artifact"]),
                sources=tuple(data.get("sources") or ()),
                char_count=int(data.get("char_count", 0)),
            )
        return cls(
            file_id=str(data["file_id"]),
            offset=int(data["offset"]),
            length=int(data["length"]),
            char_count=int(data.get("char_count", 0)),
        )


@dataclass(frozen=True)
class EvidenceManifest:
    """Combined transcript and evidence chunks produced by BuildJobEvidence."""

    transcript_ref: str
    chunks: Tuple[EvidenceChunk, ...] = field(default_factory=tuple)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "transcript_ref": self.transcript_ref,
            "chunks": [chunk.to_dict() for chunk in self.chunks],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "EvidenceManifest":
        return cls(
            transcript_ref=str(data["transcript_ref"]),
            chunks=tuple(EvidenceChunk.from_dict(item) for item in data.get("chunks") or ()),
        )


@dataclass(frozen=True)
class CondenseRequest:
    """Input to CondenseEvidence for reducing a bin-packed batch of chunks."""

    job_id: str
    generation: str
    chunks: Tuple[EvidenceChunk, ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "generation": self.generation,
            "chunks": [chunk.to_dict() for chunk in self.chunks],
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "CondenseRequest":
        return cls(
            job_id=str(data["job_id"]),
            generation=str(data["generation"]),
            chunks=tuple(EvidenceChunk.from_dict(item) for item in data.get("chunks") or ()),
        )


@dataclass(frozen=True)
class BriefRequest:
    """Input to GenerateJobBrief for either initial processing or reanalysis."""

    mode: str
    job_id: str
    generation: str
    transcript_ref: Optional[str] = None
    evidence_chunk: Optional[EvidenceChunk] = None
    reanalysis: Optional[ReanalysisOptions] = None

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "mode": self.mode,
            "job_id": self.job_id,
            "generation": self.generation,
        }
        if self.transcript_ref is not None:
            payload["transcript_ref"] = self.transcript_ref
        if self.evidence_chunk is not None:
            payload["evidence_chunk"] = self.evidence_chunk.to_dict()
        if self.reanalysis is not None:
            payload["reanalysis"] = self.reanalysis.to_dict()
        return payload

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BriefRequest":
        chunk_raw = data.get("evidence_chunk")
        reanalysis_raw = data.get("reanalysis")
        return cls(
            mode=str(data.get("mode") or PipelineMode.INITIAL),
            job_id=str(data["job_id"]),
            generation=str(data["generation"]),
            transcript_ref=data.get("transcript_ref"),
            evidence_chunk=(
                EvidenceChunk.from_dict(chunk_raw)
                if isinstance(chunk_raw, dict)
                else None
            ),
            reanalysis=(
                ReanalysisOptions.from_dict(reanalysis_raw)
                if isinstance(reanalysis_raw, dict)
                else None
            ),
        )


@dataclass(frozen=True)
class BriefResult:
    """Structured outcome returned by GenerateJobBrief."""

    status: str
    output_job_id: Optional[str] = None
    attempt_number: Optional[int] = None
    failure: Optional[Dict[str, Any]] = None

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"status": self.status}
        if self.output_job_id is not None:
            payload["output_job_id"] = self.output_job_id
        if self.attempt_number is not None:
            payload["attempt_number"] = self.attempt_number
        if self.failure is not None:
            payload["failure"] = self.failure
        return payload

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "BriefResult":
        return cls(
            status=str(data["status"]),
            output_job_id=data.get("output_job_id"),
            attempt_number=data.get("attempt_number"),
            failure=data.get("failure"),
        )


@dataclass(frozen=True)
class ReanalysisFinalization:
    """Input to FinalizeReanalysis after a reanalysis brief has been committed."""

    job_id: str
    output_job_id: str
    attempt_number: Optional[int]
    reanalysis: ReanalysisOptions

    def to_dict(self) -> Dict[str, Any]:
        return {
            "job_id": self.job_id,
            "output_job_id": self.output_job_id,
            "attempt_number": self.attempt_number,
            "reanalysis": self.reanalysis.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReanalysisFinalization":
        return cls(
            job_id=str(data["job_id"]),
            output_job_id=str(data["output_job_id"]),
            attempt_number=data.get("attempt_number"),
            reanalysis=ReanalysisOptions.from_dict(data["reanalysis"]),
        )


@dataclass(frozen=True)
class FailureReport:
    """Input to RecordPipelineFailure for source, job, or reanalysis failures."""

    scope: str
    job_id: str
    generation: str
    source_id: Optional[str] = None
    failure: Optional[Dict[str, Any]] = None
    reanalysis: Optional[ReanalysisOptions] = None

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "scope": self.scope,
            "job_id": self.job_id,
            "generation": self.generation,
        }
        if self.source_id is not None:
            payload["source_id"] = self.source_id
        if self.failure is not None:
            payload["failure"] = self.failure
        if self.reanalysis is not None:
            payload["reanalysis"] = self.reanalysis.to_dict()
        return payload

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FailureReport":
        reanalysis_raw = data.get("reanalysis")
        return cls(
            scope=str(data["scope"]),
            job_id=str(data["job_id"]),
            generation=str(data["generation"]),
            source_id=data.get("source_id"),
            failure=data.get("failure"),
            reanalysis=(
                ReanalysisOptions.from_dict(reanalysis_raw)
                if isinstance(reanalysis_raw, dict)
                else None
            ),
        )
