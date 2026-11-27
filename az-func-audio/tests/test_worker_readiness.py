import json

import pytest

import function_app
from triggers import health


@pytest.mark.parametrize(
    "packaged,configured,expected",
    [("abc123", "abc123", 200), ("old", "new", 503), ("", "abc123", 503), (None, "abc123", 503)],
)
def test_readiness_requires_the_running_package_release(tmp_path, monkeypatch, packaged, configured, expected):
    monkeypatch.setattr(health, "base_dir", str(tmp_path))
    monkeypatch.setenv("SONIC_RELEASE", configured)
    if packaged is not None:
        (tmp_path / "release.txt").write_text(packaged, encoding="utf-8")
    monkeypatch.setattr(health, "PACKAGED_RELEASE", health._read_packaged_release())
    response = health.worker_readiness(None)
    assert response.status_code == expected
    assert json.loads(response.get_body())["release"] == (packaged or "")


def test_old_worker_cannot_report_replaced_package(tmp_path, monkeypatch):
    monkeypatch.setattr(health, "base_dir", str(tmp_path))
    monkeypatch.setattr(health, "PACKAGED_RELEASE", "old")
    monkeypatch.setenv("SONIC_RELEASE", "new")
    (tmp_path / "release.txt").write_text("new", encoding="utf-8")
    response = health.worker_readiness(None)
    assert response.status_code == 503
    assert json.loads(response.get_body())["release"] == "old"


def test_readiness_requires_a_function_key(monkeypatch):
    monkeypatch.setattr(function_app.app, "functions_bindings", None)
    function = next(fn for fn in function_app.app.get_functions() if fn.get_function_name() == "WorkerReadiness")
    bindings = json.loads(function.get_function_json())["bindings"]
    trigger = next(binding for binding in bindings if binding["type"] == "httpTrigger")
    assert trigger["authLevel"].lower() == "function"
    assert trigger["methods"] == ["GET"]
