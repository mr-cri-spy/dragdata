"""Oversized request bodies are refused before they can exhaust a small instance."""
import json
import os
import subprocess
import sys
import tempfile

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from dragdata.api import app
from dragdata.request_limits import (
    DEFAULT_MAX_BODY_BYTES,
    BodySizeLimitMiddleware,
    max_body_bytes_from_env,
)

client = TestClient(app)

EVIDENCE = {
    "data_classification": "SYNTHETIC",
    "tax_year": 2025,
    "documents": [
        {"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 120000},
        {"document_id": "SYNTHETIC-W2-B", "field": "src:w2:box1", "amount": 80000},
    ],
}


def _padded(size: int) -> bytes:
    """A valid JSON evidence body padded with whitespace to exactly ``size`` bytes."""
    core = json.dumps(EVIDENCE).encode()
    assert size >= len(core)
    return core[:-1] + b" " * (size - len(core)) + b"}"


def _chunks(body: bytes, chunk: int = 4096):
    for start in range(0, len(body), chunk):
        yield body[start:start + chunk]


@pytest.mark.parametrize("path", [
    "/v2/calculate/evidence",
    "/v2/trace/evidence?output_field=out:1040:wages",
    "/demo/wage-aggregation",
])
def test_declared_oversized_body_is_refused_with_413(path):
    response = client.post(path, content=_padded(DEFAULT_MAX_BODY_BYTES + 1),
                           headers={"content-type": "application/json"})
    assert response.status_code == 413
    assert response.json() == {"detail": f"Request body exceeds {DEFAULT_MAX_BODY_BYTES} bytes"}


def test_streamed_body_without_content_length_is_refused_with_413():
    body = _padded(DEFAULT_MAX_BODY_BYTES * 4)
    response = client.post("/v2/calculate/evidence", content=_chunks(body),
                           headers={"content-type": "application/json"})
    assert response.status_code == 413
    assert "exceeds" in response.json()["detail"]


def test_bodies_at_the_limit_and_normal_requests_still_work():
    at_limit = client.post("/v2/calculate/evidence", content=_padded(DEFAULT_MAX_BODY_BYTES),
                           headers={"content-type": "application/json"})
    assert at_limit.status_code == 200
    assert at_limit.json()["outputs"]["out:1040:wages"]["value"] == "200000"
    normal = client.post("/v2/trace/evidence?output_field=out:1040:wages", json=EVIDENCE)
    assert normal.status_code == 200
    assert normal.json()["support"] == "SUPPORTED"
    assert client.get("/health").status_code == 200


def _tiny_echo_app(seen: list[int]) -> FastAPI:
    tiny = FastAPI()

    @tiny.post("/echo")
    async def echo(request: Request) -> dict:
        body = await request.body()
        seen.append(len(body))
        return {"bytes": len(body)}

    return tiny


def test_endpoint_never_receives_an_oversized_streamed_body():
    seen: list[int] = []
    tiny = _tiny_echo_app(seen)
    tiny.add_middleware(BodySizeLimitMiddleware, max_bytes=10)
    with TestClient(tiny) as tiny_client:
        assert tiny_client.post("/echo", content=b"0123456789").json() == {"bytes": 10}
        refused = tiny_client.post("/echo", content=iter([b"12345", b"67890", b"abcde", b"fghij"]))
    assert refused.status_code == 413
    assert seen == [10]


@pytest.mark.anyio
async def test_streaming_check_stops_reading_once_the_cap_is_passed():
    """At the ASGI level the middleware stops pulling body chunks as soon as the cap is passed."""
    seen: list[int] = []
    guarded = BodySizeLimitMiddleware(_tiny_echo_app(seen), max_bytes=10)
    chunks = [b"12345", b"67890", b"abcde", b"fghij", b"klmno"]
    pulled: list[bytes] = []
    sent: list[dict] = []

    async def receive():
        chunk = chunks[len(pulled)]
        pulled.append(chunk)
        return {"type": "http.request", "body": chunk, "more_body": len(pulled) < len(chunks)}

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
             "scheme": "http", "path": "/echo", "raw_path": b"/echo", "query_string": b"",
             "root_path": "", "headers": [(b"content-type", b"application/octet-stream")],
             "client": ("testclient", 50000), "server": ("testserver", 80)}
    await guarded(scope, receive, send)
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 413
    assert len(pulled) == 3  # 15 bytes > 10: the remaining chunks are never read
    assert seen == []


def test_a_larger_cap_for_one_part_of_the_path():
    guarded = BodySizeLimitMiddleware(app=None, max_bytes=10, path_limits={"/ws/*/files": 50})
    assert [guarded._limit_for(p) for p in ("/ws/a/files", "/ws/a/files/preview", "/ws/a/b/files", "/ws/files", "/x/ws/a/files")] == [50, 50, 10, 10, 10]


def test_datagram_file_routes_take_whole_files():
    """The app itself, since the DataGram tests run without this middleware."""
    code = ("from fastapi.testclient import TestClient; from dragdata.api import app; c = TestClient(app); h = {'x-datagram-client': 'web'}\n"
            "for p in ('uploads/preview', 'cashflow/files/preview', 'cashflow/tally/preview', 'cashflow/tds/files', 'cashflow/tds/files/preview', 'objects/o1/attachments', 'action-files', 'objects/o1/properties', 'cashflow/tds/asked'):\n"
            "    print(c.post(f'/api/dg/workspaces/ws_1/{p}?kind=books&filename=a.csv', content=b'x' * 100_000, headers=h).status_code)")
    with tempfile.TemporaryDirectory() as home:
        env = {**os.environ, "DATAGRAM_ENABLED": "true", "DATABASE_URL": f"sqlite:///{home}/dg.db", "DATAGRAM_LOCAL_STORAGE_DIR": home,
               "DATAGRAM_SESSION_SECRET": "x"}
        out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert out.stdout.split() == ["401"] * 7 + ["413"] * 2, out.stderr[-2000:]


def test_middleware_rejects_a_non_positive_cap():
    with pytest.raises(ValueError):
        BodySizeLimitMiddleware(app=None, max_bytes=0)


@pytest.mark.parametrize("raw, expected", [
    (None, DEFAULT_MAX_BODY_BYTES),
    ("", DEFAULT_MAX_BODY_BYTES),
    ("2048", 2048),
    (" 4096 ", 4096),
])
def test_cap_is_configurable_from_the_environment(raw, expected):
    environ = {} if raw is None else {"DRAGDATA_MAX_BODY_BYTES": raw}
    assert max_body_bytes_from_env(environ) == expected


@pytest.mark.parametrize("raw", ["0", "-1", "64k", "1.5"])
def test_invalid_cap_configuration_fails_at_startup(raw):
    with pytest.raises(ValueError):
        max_body_bytes_from_env({"DRAGDATA_MAX_BODY_BYTES": raw})
