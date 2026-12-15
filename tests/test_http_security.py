"""HTTP hardening: headers, rate limiting, optional API-key gate and log redaction."""
import hashlib
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from dragdata.api import app
from dragdata.http_security import (
    ApiKeyMiddleware,
    QueryStringRedactingFilter,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    api_key_digests_from_env,
    install_access_log_redaction,
    install_http_security,
)

EVIDENCE = {
    "data_classification": "SYNTHETIC",
    "tax_year": 2025,
    "documents": [{"document_id": "SYNTHETIC-W2-A", "field": "src:w2:box1", "amount": 120000}],
}
ROOT = Path(__file__).resolve().parents[1]


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# --- security headers --------------------------------------------------------------

def test_json_responses_carry_defensive_headers():
    response = TestClient(app).get("/v2/years")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
    assert "cache-control" not in response.headers


def test_docs_page_gets_frame_protection_but_no_script_blocking_policy():
    response = TestClient(app).get("/docs")  # FastAPI's page loads its own CDN scripts
    assert response.status_code == 200
    assert response.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" not in response.headers


@pytest.mark.parametrize("path", ["/", "/review-workspace"])
def test_app_pages_allow_only_their_own_scripts(path):
    import base64
    import hashlib
    import re

    response = TestClient(app).get(path)
    assert response.status_code == 200 and response.headers["x-frame-options"] == "DENY"
    policy = dict(d.strip().split(" ", 1) for d in response.headers["content-security-policy"].split(";"))
    assert policy["default-src"] == "'none'" and policy["frame-ancestors"] == "'none'"
    assert policy["connect-src"] == "'self'" and policy["object-src"] == "'none'" and policy["base-uri"] == "'none'"
    assert "'unsafe-inline'" not in policy["script-src"] and "'unsafe-eval'" not in policy["script-src"]
    inline = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", response.text, re.DOTALL)
    assert inline, "each page has an inline script"
    for body in inline:  # every inline script the page serves is allowed by its exact hash
        digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
        assert f"'sha256-{digest}'" in policy["script-src"]
    for src in re.findall(r'<script[^>]*\bsrc="([^"]+)"', response.text):  # external scripts by exact URL
        assert src in policy["script-src"].split()


def test_page_policy_lists_nothing_beyond_the_page():
    from dragdata.http_security import html_page_csp

    policy = html_page_csp("<html><body><p>no scripts</p></body></html>")
    assert "script-src 'none'" in policy
    changed = html_page_csp("<script>alert(1)</script>")
    assert changed != html_page_csp("<script>alert(2)</script>")  # the hash follows the script text


def test_post_results_are_not_cached():
    response = TestClient(app).post("/v2/calculate/evidence", json=EVIDENCE)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"


def test_headers_already_set_by_a_route_are_not_overridden():
    tiny = FastAPI()

    @tiny.get("/framed")
    def framed():
        return JSONResponse({"ok": True}, headers={"x-frame-options": "SAMEORIGIN"})

    tiny.add_middleware(SecurityHeadersMiddleware)
    response = TestClient(tiny).get("/framed")
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert response.headers["x-content-type-options"] == "nosniff"


# --- rate limiting -----------------------------------------------------------------

def test_burst_then_429_with_retry_after_then_refill():
    clock = FakeClock()
    client = TestClient(RateLimitMiddleware(app, rate_per_minute=60, burst=3, clock=clock))
    assert [client.get("/v2/years").status_code for _ in range(3)] == [200, 200, 200]
    limited = client.get("/v2/years")
    assert limited.status_code == 429
    assert limited.json() == {"detail": "Rate limit exceeded; retry later"}
    assert limited.headers["retry-after"] == "1"
    clock.now += 1.0  # one token per second at 60/minute
    assert client.get("/v2/years").status_code == 200
    assert client.get("/v2/years").status_code == 429


def test_health_checks_are_never_rate_limited():
    client = TestClient(RateLimitMiddleware(app, rate_per_minute=1, burst=1, clock=FakeClock()))
    assert client.get("/v2/years").status_code == 200
    assert client.get("/v2/years").status_code == 429
    assert all(client.get("/health").status_code == 200 for _ in range(20))


def test_clients_are_limited_independently_and_tracking_is_bounded():
    limiter = RateLimitMiddleware(app, rate_per_minute=60, burst=1, clock=FakeClock(), max_clients=2)
    assert limiter._take("198.51.100.1") == 0
    assert limiter._take("198.51.100.1") > 0
    assert limiter._take("198.51.100.2") == 0
    assert limiter._take("198.51.100.3") == 0
    assert list(limiter.buckets) == ["198.51.100.2", "198.51.100.3"]


@pytest.mark.parametrize("kwargs", [{"rate_per_minute": 0}, {"burst": 0}, {"max_clients": 0}])
def test_limiter_rejects_non_positive_settings(kwargs):
    with pytest.raises(ValueError):
        RateLimitMiddleware(app, **kwargs)


def test_default_configuration_limits_the_real_api():
    """Without overrides the shipped app allows a burst of 60, then answers 429."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("DRAGDATA_")}
    env["PYTHONPATH"] = str(ROOT / "src")
    script = (
        "from fastapi.testclient import TestClient\n"
        "from dragdata.api import app\n"
        "c = TestClient(app)\n"
        "codes = [c.get('/v2/years').status_code for _ in range(80)]\n"
        "print(codes[:60].count(200), codes.count(429), c.get('/health').status_code)\n"
    )
    out = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True,
                         check=True).stdout.split()
    first_sixty_ok, limited, health = map(int, out)
    assert first_sixty_ok == 60 and limited > 0 and health == 200


# --- optional API-key gate ---------------------------------------------------------

KEY = "example-key-for-tests-only"
DIGEST = hashlib.sha256(KEY.encode()).hexdigest()


def gated_client() -> TestClient:
    return TestClient(ApiKeyMiddleware(app, frozenset({DIGEST})))


def test_api_key_gate_refuses_missing_or_wrong_keys():
    client = gated_client()
    for headers in ({}, {"authorization": "Bearer wrong"}, {"x-api-key": "wrong"},
                    {"authorization": f"Basic {KEY}"}):
        response = client.get("/v2/years", headers=headers)
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert KEY not in response.text


def test_api_key_gate_accepts_bearer_or_header_and_exempts_health():
    client = gated_client()
    assert client.get("/v2/years", headers={"authorization": f"Bearer {KEY}"}).status_code == 200
    assert client.get("/v2/years", headers={"x-api-key": KEY}).status_code == 200
    assert client.get("/health").status_code == 200


def test_api_key_digests_are_validated():
    assert api_key_digests_from_env({}) == frozenset()
    assert api_key_digests_from_env({"DRAGDATA_API_KEY_SHA256": f" {DIGEST.upper()} ,"}) == {DIGEST}
    for bad in ("plain-text-key", DIGEST[:-1], DIGEST[:-1] + "g"):
        with pytest.raises(ValueError):
            api_key_digests_from_env({"DRAGDATA_API_KEY_SHA256": bad})
    with pytest.raises(ValueError):
        ApiKeyMiddleware(app, frozenset())


# --- installation from configuration -----------------------------------------------

def _routes_app() -> FastAPI:
    tiny = FastAPI()

    @tiny.get("/v2/years")
    def years():
        return {"years": [2024, 2025]}

    @tiny.get("/health")
    def health():
        return {"status": "ok"}

    return tiny


def test_install_from_environment_enables_the_configured_controls():
    tiny = _routes_app()
    install_http_security(tiny, {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "60", "DRAGDATA_RATE_LIMIT_BURST": "2",
                                 "DRAGDATA_API_KEY_SHA256": DIGEST})
    client = TestClient(tiny)
    assert client.get("/v2/years").status_code == 401
    ok = client.get("/v2/years", headers={"x-api-key": KEY})
    assert ok.status_code == 200 and ok.headers["x-frame-options"] == "DENY"
    assert client.get("/v2/years", headers={"x-api-key": KEY}).status_code == 429


def test_rate_limit_can_be_switched_off():
    tiny = _routes_app()
    install_http_security(tiny, {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "0", "DRAGDATA_RATE_LIMIT_BURST": "1"})
    client = TestClient(tiny)
    assert {client.get("/v2/years").status_code for _ in range(20)} == {200}


@pytest.mark.parametrize("environ", [
    {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "-1"},
    {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "fast"},
    {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "60", "DRAGDATA_RATE_LIMIT_BURST": "0"},
    {"DRAGDATA_API_KEY_SHA256": "not-a-digest"},
    # uvicorn would then take the client-written, left-most X-Forwarded-For entry as the client.
    {"FORWARDED_ALLOW_IPS": "*"},
    {"FORWARDED_ALLOW_IPS": "10.0.0.1, *"},
    {"FORWARDED_ALLOW_IPS": "0.0.0.0/0"},
    {"FORWARDED_ALLOW_IPS": "::/0"},
])
def test_invalid_configuration_fails_at_startup(environ):
    with pytest.raises(ValueError):
        install_http_security(_routes_app(), environ)


@pytest.mark.parametrize("value", ["", "127.0.0.1", "10.0.0.0/8, 172.16.0.0/12", "proxy.internal"])
def test_specific_proxy_addresses_are_accepted(value):
    install_http_security(_routes_app(), {"FORWARDED_ALLOW_IPS": value})


def test_trusting_every_forwarder_is_allowed_only_without_the_rate_limit():
    tiny = _routes_app()
    install_http_security(tiny, {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "0", "FORWARDED_ALLOW_IPS": "*"})
    assert TestClient(tiny).get("/v2/years").status_code == 200


def _spoofing_codes(app) -> list[int]:
    client = TestClient(app)
    return [client.get("/v2/years", headers={"x-forwarded-for": f"203.0.113.{i}"}).status_code
            for i in range(4)]


def _limited_app():
    tiny = _routes_app()
    install_http_security(tiny, {"DRAGDATA_RATE_LIMIT_PER_MINUTE": "60", "DRAGDATA_RATE_LIMIT_BURST": "2"})
    return tiny


def test_the_limiter_ignores_a_client_written_forwarded_for_header():
    codes = _spoofing_codes(_limited_app())
    assert codes[:2] == [200, 200] and 429 in codes[2:]


def test_uvicorn_trusting_only_specific_proxies_ignores_the_spoofed_header():
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    codes = _spoofing_codes(ProxyHeadersMiddleware(_limited_app(), trusted_hosts="127.0.0.1"))
    assert 429 in codes


def test_why_trusting_every_forwarder_is_refused():
    """uvicorn with trusted_hosts="*" takes the client-written entry, so each request gets a new key."""
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware
    codes = _spoofing_codes(ProxyHeadersMiddleware(_limited_app(), trusted_hosts="*"))
    assert codes == [200, 200, 200, 200]


# --- access-log redaction and UI supply chain ---------------------------------------

def test_access_log_lines_lose_their_query_string():
    record = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                               ("203.0.113.9:5000", "GET", "/v2/calculate/synthetic?drop=src:x&as_of=2026",
                                "1.1", 200), None)
    assert QueryStringRedactingFilter().filter(record) is True
    assert record.getMessage() == '203.0.113.9:5000 - "GET /v2/calculate/synthetic HTTP/1.1" 200'


def test_access_log_redaction_is_installed_once():
    install_access_log_redaction()
    install_access_log_redaction()
    filters = logging.getLogger("uvicorn.access").filters
    assert sum(isinstance(f, QueryStringRedactingFilter) for f in filters) == 1


def test_browser_page_pins_d3_with_subresource_integrity():
    html = (ROOT / "src" / "dragdata" / "static" / "index.html").read_text(encoding="utf-8")
    external = re.findall(r"<script[^>]+src=\"https?://[^\"]+\"[^>]*>", html)
    assert external, "expected the D3 script tag"
    for tag in external:
        assert re.search(r"@\d+\.\d+\.\d+/", tag), f"unpinned CDN version: {tag}"
        assert 'integrity="sha384-' in tag and 'crossorigin="anonymous"' in tag


def test_reviewer_ui_path_selection_does_not_dereference_null_accumulator():
    """Regression: renderTrace reduced paths from a null seed and threw on every selected line."""
    html = (ROOT / "src" / "dragdata" / "static" / "index.html").read_text(encoding="utf-8")
    assert "reduce((a,b)=>!a||b.arcs.length>a.arcs.length?b:a,null)" in html
    assert "reduce((a,b)=>b.arcs.length>a.arcs.length?b:a,null)" not in html


def test_reviewer_ui_listbox_options_use_aria_selected():
    html = (ROOT / "src" / "dragdata" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'setAttribute("aria-selected"' in html and "aria-pressed" not in html
