"""Paths used for analysis rerun artifacts."""

from storage.artifact_store import strip_container_path


def test_strip_container_path_nested():
    url = "https://storage.blob.core.windows.net/recordings/folder/file.mp3"
    assert strip_container_path(url) == "folder/file.mp3"

def test_strip_container_path_single_level():
    url = "https://storage.blob.core.windows.net/recordings/file.mp3"
    assert strip_container_path(url) == "file.mp3"
