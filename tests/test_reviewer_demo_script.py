"""The scripted reviewer walkthrough must keep matching the API it demonstrates.

The script talks HTTP to a running server; here its single transport function is pointed
at an in-process TestClient so every expectation in the script is exercised in CI.
"""
import importlib.util
import json
from pathlib import Path

from fastapi.testclient import TestClient

from dragdata.api import app

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "reviewer_demo.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("reviewer_demo", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_scripted_reviewer_step_passes_against_the_api(monkeypatch):
    demo = _load_script()
    client = TestClient(app)

    def call(base: str, path: str, body: dict | None = None) -> tuple[int, dict]:
        response = client.post(path, json=body) if body else client.get(path)
        return response.status_code, response.json()

    monkeypatch.setattr(demo, "call", call)
    demo.walkthrough("")
    assert demo.FAILED == []
    titles = [line for line in demo.LOG if line.startswith("## ")]
    assert len(titles) == 15
    assert any("Trace the wage output" in t for t in titles)
    assert any("BLOCKED, never zero" in t for t in titles)
    json.dumps(demo.LOG)  # the transcript is plain text
