"""The hosted acceptance runner passes on this build and fails on a stale or unhardened one."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dragdata.api import app
from dragdata.http_security import install_http_security

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("hosted_acceptance", ROOT / "scripts" / "hosted_acceptance.py")
assert spec and spec.loader
hosted = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = hosted  # dataclasses look up their module while the class is built
spec.loader.exec_module(hosted)

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _via(client: TestClient):
    """Send the runner's requests to the app in-process instead of over the network."""
    def request(base, path, method="GET", body=None, content_type=None):
        headers = {"content-type": content_type} if content_type else {}
        r = client.request(method, path, content=body, headers=headers)
        return hosted.Response(r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.content)
    return request


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("DRAGDATA_BUILD_COMMIT", COMMIT)
    with TestClient(app) as c:
        yield c


def _failed(report):
    return {c["check"] for c in report.checks if c["status"] == "FAIL"}


def test_all_checks_pass_on_this_build(client, monkeypatch):
    monkeypatch.setattr(hosted, "request", _via(client))
    report = hosted.run_checks("http://in-process", expect_commit=COMMIT)
    assert report.passed, report.checks
    names = {c["check"] for c in report.checks}
    assert {"health_build_identity", "json_security_headers", "page_policy:/", "page_policy:/review-workspace",
            "request_body_limit", "missing_evidence_blocks_without_values",
            "only_synthetic_data_accepted"} <= names


def test_a_different_deployed_commit_fails(client, monkeypatch):
    monkeypatch.setattr(hosted, "request", _via(client))
    report = hosted.run_checks("http://in-process", expect_commit="fedcba9")
    assert _failed(report) == {"health_build_identity"}


def test_a_short_expected_commit_matches_the_full_one(client, monkeypatch):
    monkeypatch.setattr(hosted, "request", _via(client))
    assert hosted.run_checks("http://in-process", expect_commit=COMMIT[:7]).passed


def test_a_stale_unhardened_build_fails(monkeypatch):
    """What the hosted demo served on 2026-12-15: no build commit, no headers, no review page."""
    def stale(base, path, method="GET", body=None, content_type=None):
        if path == "/health":
            return hosted.Response(200, {}, json.dumps({"status": "ok", "mode": "synthetic_demo"}).encode())
        if path == "/review-workspace":
            return hosted.Response(404, {}, b'{"detail":"Not Found"}')
        return hosted.Response(200, {"content-type": "text/html"}, b"<html></html>")
    monkeypatch.setattr(hosted, "request", stale)
    failed = _failed(hosted.run_checks("http://stale"))
    assert {"health_build_identity", "json_security_headers", "page_policy:/",
            "page_policy:/review-workspace", "request_body_limit"} <= failed


def _rate_check(report):
    return next(c for c in report.checks if c["check"] == "rate_limit")


def test_the_rate_limit_check_is_off_unless_asked(client, monkeypatch):
    monkeypatch.setattr(hosted, "request", _via(client))
    assert "rate_limit" not in {c["check"] for c in hosted.run_checks("http://in-process").checks}


def test_the_rate_limit_check_fails_when_no_limit_is_enforced(client, monkeypatch):
    # tests/conftest.py turns the limiter off for the test app, like a deployment that forgot it.
    monkeypatch.setattr(hosted, "request", _via(client))
    assert _rate_check(hosted.run_checks("http://in-process", rate_limit_burst=20))["status"] == "FAIL"


def test_the_rate_limit_check_passes_when_a_limit_is_enforced(monkeypatch):
    limited = FastAPI()

    @limited.get("/v2/years")
    def years() -> dict:
        return {"years": [2024, 2025]}

    install_http_security(limited, {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "60", "DRAGDATA_RATE_LIMIT_BURST": "5"})
    with TestClient(limited) as c:
        monkeypatch.setattr(hosted, "request", _via(c))
        rate = _rate_check(hosted.run_checks("http://in-process", rate_limit_burst=20))
    assert rate["status"] == "PASS", rate


def test_the_cli_exit_code_follows_the_result(client, monkeypatch, capsys):
    monkeypatch.setattr(hosted, "request", _via(client))
    assert hosted.main(["--base", "http://in-process", "--expect-commit", COMMIT]) == 0
    assert "ALL CHECKS PASSED" in capsys.readouterr().out
    assert hosted.main(["--base", "http://in-process", "--expect-commit", "fedcba9"]) == 1
