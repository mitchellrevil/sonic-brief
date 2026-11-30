"""Identify the package loaded by this process, independently of app settings."""

from pathlib import Path


def read_packaged_release(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""
