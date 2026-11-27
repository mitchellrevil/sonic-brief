"""Construct worker dependencies lazily; reuse cloud clients across invocations."""

from functools import lru_cache

from config import AppConfig
from jobs.rerun_analysis import AnalysisRerun
from jobs.analysis_requests import AnalysisRequests
from jobs.rerun_delivery import AnalysisRerunDelivery
from analysis.model_client import AnalysisModelClient
from transcripts.speech import SpeechTranscription
from blob_files import BlobFiles


@lru_cache(maxsize=1)
def get_config() -> AppConfig:
    return AppConfig()


@lru_cache(maxsize=1)
def get_blob_files() -> BlobFiles:
    return BlobFiles(config=get_config())


@lru_cache(maxsize=1)
def get_speech() -> SpeechTranscription:
    storage_service = get_blob_files()
    return SpeechTranscription(
        config=get_config(),
        storage_service=storage_service,
        storage_credential=storage_service.credential,
    )


@lru_cache(maxsize=1)
def get_analysis_model() -> AnalysisModelClient:
    return AnalysisModelClient(config=get_config())


def clear_client_cache() -> None:
    get_config.cache_clear()
    get_blob_files.cache_clear()
    get_speech.cache_clear()
    get_analysis_model.cache_clear()
    get_job_records.cache_clear()


def build_analysis_rerun() -> AnalysisRerun:
    return AnalysisRerun(
        config_factory=AppConfig,
        storage_service_factory=get_blob_files,
        analysis_service_factory=get_analysis_model,
    )


def build_rerun_delivery() -> AnalysisRerunDelivery:
    from jobs.job_records import JobRecords

    config = AppConfig()
    return AnalysisRerunDelivery(
        operation_store=AnalysisRequests(JobRecords(config)),
        reprocess_service=build_analysis_rerun(),
    )


@lru_cache(maxsize=1)
def get_job_records():
    from jobs.job_records import JobRecords

    return JobRecords(get_config())


def build_file_preparation():
    from transcripts.documents import DocumentTextExtractor
    from transcripts.prepare_file import PrepareFileText

    config = get_config()
    blobs = get_blob_files()
    return PrepareFileText(
        cosmos=get_job_records(),
        config=config,
        storage=blobs,
        document_text_extractor=DocumentTextExtractor(config, blobs),
        speech=get_speech(),
        get_analysis_model=get_analysis_model,
    )


def build_combined_analysis(run):
    from jobs.combined_analysis import CombinedAnalysis
    from jobs.file_progress import FileProgress

    return CombinedAnalysis(
        FileProgress(get_job_records(), run),
        get_config(),
        get_blob_files(),
        get_analysis_model(),
    )
