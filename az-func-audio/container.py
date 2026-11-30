"""Lazy singleton dependency container for the Azure Functions worker.

Reuses cloud SDK clients (CosmosClient, BlobServiceClient, Speech session,
AnalysisModelClient) across invocations instead of creating per-message clients.
"""

from __future__ import annotations

from typing import Optional

from analysis.model_client import AnalysisModelClient
from blob_files import BlobFiles
from config import AppConfig
from services.brief_generator import BriefGenerator
from services.evidence_builder import EvidenceBuilder
from services.source_extractor import SourceExtractor
from storage.artifact_store import ArtifactStore
from storage.job_store import JobStore
from transcripts.documents import DocumentTextExtractor
from transcripts.speech import SpeechTranscription


class WorkerContainer:
    """Own process-wide worker singletons and construct domain services on demand."""

    def __init__(self) -> None:
        self._config: Optional[AppConfig] = None
        self._blob_files: Optional[BlobFiles] = None
        self._job_store: Optional[JobStore] = None
        self._artifact_store: Optional[ArtifactStore] = None
        self._speech: Optional[SpeechTranscription] = None
        self._analysis_model: Optional[AnalysisModelClient] = None
        self._document_extractor: Optional[DocumentTextExtractor] = None

    @property
    def config(self) -> AppConfig:
        if self._config is None:
            self._config = AppConfig()
        return self._config

    @property
    def blob_files(self) -> BlobFiles:
        if self._blob_files is None:
            self._blob_files = BlobFiles(config=self.config)
        return self._blob_files

    @property
    def job_store(self) -> JobStore:
        if self._job_store is None:
            self._job_store = JobStore(config=self.config)
        return self._job_store

    @property
    def artifact_store(self) -> ArtifactStore:
        if self._artifact_store is None:
            self._artifact_store = ArtifactStore(
                config=self.config,
                blobs=self.blob_files,
                job_store=self.job_store,
            )
        return self._artifact_store

    @property
    def speech(self) -> SpeechTranscription:
        if self._speech is None:
            blobs = self.blob_files
            self._speech = SpeechTranscription(
                config=self.config,
                storage_service=blobs,
                storage_credential=blobs.credential,
            )
        return self._speech

    @property
    def analysis_model(self) -> AnalysisModelClient:
        if self._analysis_model is None:
            self._analysis_model = AnalysisModelClient(config=self.config)
        return self._analysis_model

    @property
    def document_extractor(self) -> DocumentTextExtractor:
        if self._document_extractor is None:
            self._document_extractor = DocumentTextExtractor(
                self.config, self.blob_files
            )
        return self._document_extractor

    def source_extractor(self) -> SourceExtractor:
        return SourceExtractor(
            job_store=self.job_store,
            artifact_store=self.artifact_store,
            config=self.config,
            document_extractor=self.document_extractor,
            speech=self.speech,
            get_analysis_model=lambda: self.analysis_model,
        )

    def evidence_builder(self) -> EvidenceBuilder:
        return EvidenceBuilder(
            job_store=self.job_store,
            artifact_store=self.artifact_store,
            model_client=self.analysis_model,
        )

    def brief_generator(self) -> BriefGenerator:
        return BriefGenerator(
            job_store=self.job_store,
            artifact_store=self.artifact_store,
            config=self.config,
            model_client=self.analysis_model,
        )

    def reset(self) -> None:
        """Clear all cached clients (primarily for test isolation)."""
        self._config = None
        self._blob_files = None
        self._job_store = None
        self._artifact_store = None
        self._speech = None
        self._analysis_model = None
        self._document_extractor = None


container = WorkerContainer()
