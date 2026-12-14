"""The runtime image ships without PyMuPDF, and /health reports the deployed commit."""
from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dragdata.api import app

ROOT = Path(__file__).parents[1]
client = TestClient(app)
SHA = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(autouse=True)
def _no_build_env(monkeypatch):
    monkeypatch.delenv("DRAGDATA_BUILD_COMMIT", raising=False)
    monkeypatch.delenv("RENDER_GIT_COMMIT", raising=False)


def _commit() -> str:
    return client.get("/health").json()["build"]["commit"]


def test_health_reports_unknown_without_a_build_commit():
    body = client.get("/health").json()
    assert body["mode"] == "synthetic_demo"
    assert body["build"] == {"version": app.version, "commit": "unknown"}


def test_health_reports_the_commit_baked_into_the_image(monkeypatch):
    monkeypatch.setenv("DRAGDATA_BUILD_COMMIT", SHA)
    monkeypatch.setenv("RENDER_GIT_COMMIT", "f" * 40)
    assert _commit() == SHA


def test_health_falls_back_to_the_host_commit_when_the_image_says_unknown(monkeypatch):
    monkeypatch.setenv("DRAGDATA_BUILD_COMMIT", "unknown")
    monkeypatch.setenv("RENDER_GIT_COMMIT", SHA.upper())
    assert _commit() == SHA


@pytest.mark.parametrize("value", ["main", "<script>", "0123456", "g" * 40, "a" * 41, ""])
def test_health_ignores_values_that_are_not_commit_ids(monkeypatch, value):
    monkeypatch.setenv("DRAGDATA_BUILD_COMMIT", value)
    expected = value if value == "0123456" else "unknown"
    assert _commit() == expected


def test_pymupdf_is_an_optional_extra_not_a_runtime_dependency():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert not any(dep.lower().startswith("pymupdf") for dep in project["dependencies"])
    extras = project["optional-dependencies"]
    assert any(dep.startswith("pymupdf") for dep in extras["pdf"])
    assert not any(dep.startswith("pymupdf") for dep in extras["dev"])


def test_the_api_does_not_import_pymupdf():
    code = "import sys, dragdata.api; print(any(m in sys.modules for m in ('pymupdf', 'fitz')))"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "False"


BLOCK_PYMUPDF = (
    "import importlib.abc, sys\n"
    "class Block(importlib.abc.MetaPathFinder):\n"
    "    def find_spec(self, name, path=None, target=None):\n"
    "        if name in ('pymupdf', 'fitz'):\n"
    "            raise ImportError(name)\n"
    "sys.meta_path.insert(0, Block())\n"
)


def test_the_pdf_locator_names_the_missing_extra():
    code = BLOCK_PYMUPDF + "try:\n    import dragdata.pdf_locator\nexcept ImportError as exc:\n    print(exc)\n"
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert '.[pdf]' in out and "AGPL" in out


def test_reconcile_package_helpers_import_without_pymupdf_and_the_cli_fails_early(tmp_path):
    code = BLOCK_PYMUPDF + (
        "from pathlib import Path\n"
        "from decimal import Decimal\n"
        "from dragdata.reconcile_package import Package, salt_limit_2025\n"
        "print(salt_limit_2025(Decimal('100000')))\n"
        "try:\n"
        f"    Package(Path({str(tmp_path)!r}), Path({str(tmp_path)!r}))\n"
        "except ImportError as exc:\n"
        "    print('needs extra:', '.[pdf]' in str(exc))\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.splitlines()[-1] == "needs extra: True"


def test_the_image_installs_the_core_package_and_records_the_commit():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "python -m pip install --no-cache-dir ." in dockerfile
    assert "[pdf]" not in dockerfile and "[dev]" not in dockerfile
    assert "ARG BUILD_COMMIT=unknown" in dockerfile
    assert "ENV DRAGDATA_BUILD_COMMIT=${BUILD_COMMIT}" in dockerfile
