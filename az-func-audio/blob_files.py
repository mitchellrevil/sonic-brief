import os
from typing import Optional, Any
from azure.storage.blob import BlobServiceClient, BlobSasPermissions, generate_blob_sas
from azure.core.exceptions import AzureError
from datetime import UTC, datetime, timedelta
import time
from urllib.parse import unquote, urlparse

from config import AppConfig
from core.logging import get_logger

logger = get_logger(__name__)

STORAGE_SERVICE_ERRORS = (AzureError, RuntimeError, OSError, ValueError, TypeError)
MARKDOWN_PARSE_ERRORS = (ValueError, TypeError, AttributeError)
MARKDOWN_IMPORT_ERRORS = (ImportError, ModuleNotFoundError)


def is_recording_blob_url(blob_url: str, config: AppConfig) -> bool:
    """Accept unsigned file references in this worker's recordings container."""
    location = urlparse(blob_url)
    account = urlparse(config.storage_account_url)
    container_path = f"{account.path.rstrip('/')}/{config.storage_recordings_container}/"
    return (
        location.scheme == account.scheme
        and location.netloc == account.netloc
        and not location.query
        and not location.fragment
        and location.path.startswith(container_path)
    )


def _preview(text: Optional[str], n: int = 120) -> str:
    if not text:
        return text or ""
    normalized = " ".join(text.replace("\r", " ").replace("\n", " ").split())
    return normalized if len(normalized) <= n else normalized[:n] + "â€¦"


class StorageServiceError(Exception):
    """Custom exception for storage service errors."""
    pass

class BlobFiles:
    def __init__(self, config: AppConfig, credential: Any = None, blob_service_client: BlobServiceClient = None) -> None:
        """Initialize the BlobFiles with config, optional credential, and blob service client."""
        self.config = config
        if self.config.storage_account_key:
            self.credential = self.config.storage_account_key
        elif credential is not None:
            self.credential = credential
        else:
            try:
                from azure.identity import DefaultAzureCredential
                self.credential = DefaultAzureCredential()
            except (ImportError, ModuleNotFoundError):
                self.credential = None

        # Initialize blob service client
        self.blob_service_client = blob_service_client if blob_service_client is not None else BlobServiceClient(
            account_url=self.config.storage_account_url,
            credential=self.credential,
        )

    def upload_file(self, file_path: str, original_filename: str) -> str:
        """Upload a file to blob storage and return the blob URL."""
        try:
            container_client = self.blob_service_client.get_container_client(
                self.config.storage_recordings_container
            )            # Generate blob name with date and nested structure including timestamp for uniqueness
            now = datetime.now(UTC)
            current_date = now.strftime("%Y-%m-%d")
            timestamp = now.strftime("%H%M%S_%f")[:-3]  # HHMMSS_milliseconds
            file_name_without_ext = os.path.splitext(original_filename)[0]
            # Include timestamp in both folder and filename to ensure uniqueness
            blob_name = f"{current_date}/{file_name_without_ext}_{timestamp}/{original_filename}"

            blob_client = container_client.get_blob_client(blob_name)

            # Upload the file
            logger.info("storage.file_upload_started", blob_name=blob_name)
            with open(file_path, "rb") as f:
                file_data = f.read()
            blob_client.upload_blob(file_data, overwrite=True)

            return blob_client.url

        except AzureError as e:
            logger.error("storage.file_upload_azure_failed", error=str(e), error_type=type(e).__name__)
            raise StorageServiceError(f"Azure storage error: {str(e)}") from e
        except STORAGE_SERVICE_ERRORS as e:
            logger.error("storage.file_upload_failed", error=str(e), error_type=type(e).__name__)
            raise StorageServiceError(f"Error uploading file: {str(e)}") from e

    def upload_text(
        self, container_name: str, blob_name: str, text_content: str
    ) -> str:
        """Upload text content to blob storage and return the blob URL."""
        try:
            container_client = self.blob_service_client.get_container_client(
                container_name
            )
            blob_client = container_client.get_blob_client(blob_name)

            blob_client.upload_blob(text_content.encode("utf-8"), overwrite=True)
            return blob_client.url
        except STORAGE_SERVICE_ERRORS as e:
            logger.error("storage.text_upload_failed", error=str(e), error_type=type(e).__name__)
            raise StorageServiceError(f"Error uploading text: {str(e)}") from e

    def upload_text_to_blob(self, blob_url: str, text_content: str) -> str:
        """Replace the blob at `blob_url` with UTF-8 text content."""
        try:
            container_name, blob_name = self._parse_blob_url(blob_url)
            container_client = self.blob_service_client.get_container_client(container_name)
            blob_client = container_client.get_blob_client(blob_name)
            blob_client.upload_blob(text_content.encode("utf-8"), overwrite=True)
            return blob_client.url
        except STORAGE_SERVICE_ERRORS as e:
            logger.error("storage.text_reupload_failed", error=str(e), error_type=type(e).__name__)
            raise StorageServiceError(f"Error replacing text blob: {str(e)}") from e

    def download_text_from_blob(self, blob_url: str) -> str:
        """Download the blob at `blob_url` and return the decoded text."""
        return self._download_blob(blob_url, as_text=True)

    def _parse_blob_url(self, blob_url: str) -> tuple[str, str]:
        """Extract the container and blob name from a blob URL.

        Raises ValueError for malformed URLs.
        """
        parsed = urlparse(blob_url)

        path = parsed.path
        if parsed.scheme and parsed.netloc:
            account_path = urlparse(self.config.storage_account_url).path.rstrip("/")
            path = unquote(path.removeprefix(account_path + "/"))
        path_parts = path.lstrip("/").split("/", 1)
        if len(path_parts) < 2:
            raise ValueError("Invalid blob url: missing container or blob name")
        container = path_parts[0]
        blob_name = path_parts[1]


        return container, blob_name

    def generate_sas_url(self, blob_url: str, expiry_hours: int = 1) -> str:
        """Generate a read-only SAS URL for a blob.

        This uses the account key when configured, otherwise it falls back to
        a user delegation key from the BlobServiceClient.
        """
        try:
            container, blob_name = self._parse_blob_url(blob_url)

            # Expiry time for SAS
            expiry = datetime.now(UTC) + timedelta(hours=expiry_hours)

            # Account name from the configured account URL
            account_name = None
            if self.config.storage_account_url:
                # storage_account_url like https://<account>.blob.core.windows.net
                parsed_account = urlparse(self.config.storage_account_url)
                account_name = parsed_account.netloc.split(".")[0]

            account_key = self.config.storage_account_key
            if account_key:
                start = time.perf_counter()
                sas = generate_blob_sas(
                    account_name=account_name,
                    container_name=container,
                    blob_name=blob_name,
                    account_key=account_key,
                    permission=BlobSasPermissions(read=True),
                    expiry=expiry,
                )
                end = time.perf_counter()
                logger.info(
                    "storage.sas_generated",
                    blob_url=blob_url,
                    elapsed_ms=int((end - start) * 1000),
                    method="account_key",
                )
            elif self.credential is not None and hasattr(self.blob_service_client, "get_user_delegation_key"):
                start = time.perf_counter()
                # Use user delegation key; start now and expire at expiry
                key = self.blob_service_client.get_user_delegation_key(datetime.now(UTC), expiry)
                sas = generate_blob_sas(
                    account_name=account_name,
                    container_name=container,
                    blob_name=blob_name,
                    user_delegation_key=key,
                    permission=BlobSasPermissions(read=True),
                    expiry=expiry,
                )
                end = time.perf_counter()
                logger.info(
                    "storage.sas_generated",
                    blob_url=blob_url,
                    elapsed_ms=int((end - start) * 1000),
                    method="user_delegation_key",
                )
            else:
                raise StorageServiceError("Storage account key or token credential is required")

            if not sas:
                raise StorageServiceError("Failed to generate SAS token")

            # Append SAS to original blob URL (strip existing query if present)
            delimiter = "&" if "?" in blob_url else "?"
            return f"{blob_url}{delimiter}{sas}"

        except STORAGE_SERVICE_ERRORS as e:
            logger.error("Failed to generate SAS URL", exc_info=True)
            raise StorageServiceError(f"Failed to generate SAS URL: {str(e)}") from e

    def delete_candidate(self, location):
        """Discard a unique attempt artifact after losing its publishing claim."""
        from azure.core.exceptions import ResourceNotFoundError
        container, name = self._parse_blob_url(location)
        try:
            self.blob_service_client.get_blob_client(container, name).delete_blob()
        except ResourceNotFoundError:
            pass

    def upload_stream(self, container, name, stream):
        self.blob_service_client.get_blob_client(container, name).upload_blob(stream, overwrite=True)

    def read_text_range(self, location, offset, length):
        container, name = self._parse_blob_url(location)
        blob = self.blob_service_client.get_blob_client(container, name)
        return blob.download_blob(offset=offset, length=length).readall().decode("utf-8")

    def read_bytes(self, location: str) -> bytes:
        """Read an absolute URL, a container-relative path or a bare recording name."""
        parsed = urlparse(location)
        if parsed.netloc and parsed.query:
            from azure.storage.blob import BlobClient
            client = BlobClient.from_blob_url(location)
        else:
            if not parsed.netloc and "/" not in location.strip("/"):
                container, name = self.config.storage_recordings_container, location.strip("/")
            else:
                container, name = self._parse_blob_url(location)
            client = self.blob_service_client.get_container_client(container).get_blob_client(name)
        return client.download_blob().readall()

    def _download_blob(self, blob_url: str, as_text: bool = False) -> Optional[Any]:
        """Internal helper to download blob content synchronously.

        Returns decoded text when as_text=True, raw bytes when as_text=False,
        or None on failure.
        """
        if not blob_url:
            return None
        try:
            blob_data = self.read_bytes(blob_url)

            if as_text:
                try:
                    return blob_data.decode("utf-8")
                except UnicodeDecodeError:
                    # Fallback to latin-1 if utf-8 fails
                    try:
                        return blob_data.decode("latin-1")
                    except UnicodeDecodeError:
                        logger.exception("Failed to decode blob as text")
                        return None

            return blob_data
        except STORAGE_SERVICE_ERRORS:
            logger.error("Failed to download blob content", exc_info=True)
            return None
