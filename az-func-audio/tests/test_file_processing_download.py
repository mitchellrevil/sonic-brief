import pytest
from unittest.mock import Mock
from urllib.parse import urlparse

from transcripts.documents import DocumentTextExtractor


@pytest.mark.parametrize(("location", "name"), [
    ("https://testaccount.blob.core.windows.net/recordings/2026/abc/file%20one.txt", "2026/abc/file one.txt"),
    ("recordings/2026/abc/file.txt", "2026/abc/file.txt"),
    ("only_file.txt", "only_file.txt"),
])
def test_document_downloads(file_processing_service, location, name):
    client = file_processing_service.storage_service.blob_service_client
    blob = client.get_container_client.return_value.get_blob_client.return_value
    blob.download_blob.return_value.readall.return_value = b"document"
    assert file_processing_service._download_blob(location) == "document"
    client.get_container_client.assert_called_with("recordings")
    client.get_container_client.return_value.get_blob_client.assert_called_with(name)


def test_download_blob_url_with_sas_uses_from_blob_url(file_processing_service, monkeypatch):
    blob_url = 'https://testaccount.blob.core.windows.net/recordings/2026/abc/file.txt?sv=mock'

    mock_stream = Mock()
    mock_stream.readall = Mock(return_value=b"sas content")
    mock_blob_client = Mock()
    mock_blob_client.download_blob = Mock(return_value=mock_stream)

    # Fake BlobClient.from_blob_url to return our mock blob_client
    class FakeBlobClient:
        @classmethod
        def from_blob_url(cls, url):
            assert url == blob_url
            return mock_blob_client

    monkeypatch.setattr('azure.storage.blob.BlobClient', FakeBlobClient)

    svc = file_processing_service
    res = svc._download_blob(blob_url, as_text=True)

    assert res == "sas content"
