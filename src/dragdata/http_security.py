"""HTTP hardening for the public, synthetic-data demonstrator.

These controls reduce abuse and accidental disclosure for a stateless demo. They
are not production authentication, authorization or tenant isolation; see
docs/SECURITY_PRIVACY.md for what remains open.

Configuration (all optional):

- ``DRAGDATA_RATE_LIMIT_PER_MINUTE`` — sustained requests per minute per client
  address (default 120; ``0`` disables the limiter). ``/health`` is never limited.
- ``DRAGDATA_RATE_LIMIT_BURST`` — requests allowed at once before the sustained
  rate applies (default 60).
- ``DRAGDATA_API_KEY_SHA256`` — comma-separated hex SHA-256 digests of accepted
  API keys. When set, every route except ``/health`` requires
  ``Authorization: Bearer <key>`` or ``X-API-Key: <key>``. Unset (the default)
  leaves the public demo open.

uvicorn's own ``FORWARDED_ALLOW_IPS`` decides whose ``X-Forwarded-For`` header it
believes. With ``*`` (or a ``/0`` network) uvicorn takes the left-most entry, which the
client writes, so every request could pick its own rate-limit key. That setting is
refused while the rate limit is on; list the proxy's addresses instead.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import math
import os
import re
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence

DEFAULT_RATE_PER_MINUTE = 120
DEFAULT_BURST = 60
MAX_TRACKED_CLIENTS = 4096
UNLIMITED_PATHS = frozenset({"/health"})

BASE_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
)
# JSON is never meant to be rendered. The app's own HTML pages get a per-page policy from
# html_page_csp(); FastAPI's /docs page loads its own CDN scripts and keeps the frame
# protection above only.
JSON_CSP = (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'")


_INLINE_SCRIPT = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.DOTALL | re.IGNORECASE)
_EXTERNAL_SCRIPT = re.compile(r"<script[^>]*\bsrc=\"(https://[^\"]+)\"", re.IGNORECASE)


def html_page_csp(html: str) -> str:
    """Content-Security-Policy for one of the app's own HTML pages.

    Scripts run only if they are the page's own inline scripts (allowed by SHA-256 hash)
    or an external script at the exact URL the page names (which also carries an SRI
    hash). Requests go to the same origin only, and nothing may frame the page. Styles
    allow 'unsafe-inline' because the pages use style attributes; styles cannot run code.
    """
    hashes = [base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode()
              for body in _INLINE_SCRIPT.findall(html)]
    scripts = [*_EXTERNAL_SCRIPT.findall(html), *(f"'sha256-{h}'" for h in hashes)]
    return "; ".join([
        "default-src 'none'",
        "script-src " + (" ".join(scripts) or "'none'"),
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "object-src 'none'",
    ])


def _send_json_factory(send):
    async def send_json(status: int, detail: str, extra: Sequence[tuple[bytes, bytes]] = ()) -> None:
        body = json.dumps({"detail": detail}, separators=(",", ":")).encode()
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()), *extra],
        })
        await send({"type": "http.response.body", "body": body})
    return send_json


class SecurityHeadersMiddleware:
    """Add defensive headers to every HTTP response without overriding ones already set.

    JSON responses also get a deny-all Content-Security-Policy, and responses to POST
    requests get ``Cache-Control: no-store`` because they echo submitted values.
    """

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_post = scope.get("method") == "POST"

        async def send_with_headers(message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                content_type = next((v for n, v in headers if n.lower() == b"content-type"), b"")
                additions = list(BASE_HEADERS)
                if content_type.startswith(b"application/json"):
                    additions.append(JSON_CSP)
                if is_post:
                    additions.append((b"cache-control", b"no-store"))
                headers.extend((n, v) for n, v in additions if n not in present)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RateLimitMiddleware:
    """Token-bucket limit per client address, answering 429 with ``Retry-After``.

    The key is the ASGI client host. Behind a reverse proxy that is the proxy's address
    unless uvicorn runs with ``--forwarded-allow-ips`` set to the proxy, in which case
    the limit acts as one shared limit for all clients. State is per process and is
    bounded to ``MAX_TRACKED_CLIENTS`` keys (least recently seen are evicted).
    """

    def __init__(self, app, rate_per_minute: int = DEFAULT_RATE_PER_MINUTE,
                 burst: int = DEFAULT_BURST, clock: Callable[[], float] = time.monotonic,
                 max_clients: int = MAX_TRACKED_CLIENTS) -> None:
        if rate_per_minute <= 0 or burst <= 0 or max_clients <= 0:
            raise ValueError("rate_per_minute, burst and max_clients must be positive")
        self.app = app
        self.rate = rate_per_minute / 60.0
        self.burst = float(burst)
        self.clock = clock
        self.max_clients = max_clients
        self.buckets: OrderedDict[str, tuple[float, float]] = OrderedDict()

    def _take(self, key: str) -> float:
        """Spend one token for ``key``; return 0 if allowed, otherwise seconds to wait."""
        now = self.clock()
        tokens, last = self.buckets.pop(key, (self.burst, now))
        tokens = min(self.burst, tokens + (now - last) * self.rate)
        if tokens >= 1.0:
            self.buckets[key] = (tokens - 1.0, now)
            wait = 0.0
        else:
            self.buckets[key] = (tokens, now)
            wait = (1.0 - tokens) / self.rate
        while len(self.buckets) > self.max_clients:
            self.buckets.popitem(last=False)
        return wait

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope.get("path") in UNLIMITED_PATHS:
            await self.app(scope, receive, send)
            return
        client = scope.get("client") or ("unknown", 0)
        wait = self._take(str(client[0]))
        if wait > 0:
            await _send_json_factory(send)(
                429, "Rate limit exceeded; retry later",
                [(b"retry-after", str(max(1, math.ceil(wait))).encode())])
            return
        await self.app(scope, receive, send)


class ApiKeyMiddleware:
    """Optional shared-secret gate for non-public deployments (off unless configured).

    Only SHA-256 digests of accepted keys are configured, so the keys themselves never
    appear in configuration files. This is an interim access gate, not user
    authentication: it has no identities, roles, tenant isolation or audit trail.
    """

    def __init__(self, app, key_digests: frozenset[str]) -> None:
        if not key_digests:
            raise ValueError("at least one key digest is required")
        self.app = app
        self.key_digests = tuple(sorted(key_digests))

    def _accepted(self, key: str) -> bool:
        digest = hashlib.sha256(key.encode()).hexdigest()
        matched = False
        for candidate in self.key_digests:  # compare against every digest in constant time
            matched |= hmac.compare_digest(digest, candidate)
        return matched

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or scope.get("path") in UNLIMITED_PATHS:
            await self.app(scope, receive, send)
            return
        presented = None
        for name, value in scope.get("headers", ()):
            if name == b"authorization":
                scheme, _, token = value.decode("latin-1").partition(" ")
                if scheme.lower() == "bearer" and token.strip():
                    presented = token.strip()
            elif name == b"x-api-key" and value.strip():
                presented = value.decode("latin-1").strip()
        if presented is None or not self._accepted(presented):
            await _send_json_factory(send)(
                401, "A valid API key is required", [(b"www-authenticate", b"Bearer")])
            return
        await self.app(scope, receive, send)


def _positive_or_zero(environ: Mapping[str, str], name: str, default: int) -> int:
    raw = environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a non-negative integer") from exc
    if value < 0:
        raise ValueError(f"{name} must be a non-negative integer")
    return value


def api_key_digests_from_env(environ: Mapping[str, str] = os.environ) -> frozenset[str]:
    raw = environ.get("DRAGDATA_API_KEY_SHA256", "")
    digests = frozenset(part.strip().lower() for part in raw.split(",") if part.strip())
    for digest in digests:
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("DRAGDATA_API_KEY_SHA256 must list hex SHA-256 digests")
    return digests


def _trusts_every_forwarder(environ: Mapping[str, str]) -> bool:
    """True when uvicorn's ``FORWARDED_ALLOW_IPS`` trusts any peer's ``X-Forwarded-For``."""
    for entry in environ.get("FORWARDED_ALLOW_IPS", "").split(","):
        entry = entry.strip()
        if entry == "*":
            return True
        try:
            if ipaddress.ip_network(entry, strict=False).prefixlen == 0:
                return True
        except ValueError:
            continue  # a host name or literal; uvicorn compares those exactly
    return False


def install_http_security(app, environ: Mapping[str, str] = os.environ) -> None:
    """Register the controls on a Starlette/FastAPI app according to ``environ``.

    Order, outermost first: security headers, rate limit, optional API key gate.
    Invalid configuration raises at startup rather than silently disabling a control.
    """
    digests = api_key_digests_from_env(environ)
    if digests:
        app.add_middleware(ApiKeyMiddleware, key_digests=digests)
    rate = _positive_or_zero(environ, "DRAGDATA_RATE_LIMIT_PER_MINUTE", DEFAULT_RATE_PER_MINUTE)
    burst = _positive_or_zero(environ, "DRAGDATA_RATE_LIMIT_BURST", DEFAULT_BURST)
    if rate:
        if burst == 0:
            raise ValueError("DRAGDATA_RATE_LIMIT_BURST must be positive when rate limiting is on")
        if _trusts_every_forwarder(environ):
            raise ValueError("FORWARDED_ALLOW_IPS trusts every client's X-Forwarded-For, so a client could "
                             "choose its own rate-limit key; list the proxy addresses instead")
        app.add_middleware(RateLimitMiddleware, rate_per_minute=rate, burst=burst)
    app.add_middleware(SecurityHeadersMiddleware)


class QueryStringRedactingFilter(logging.Filter):
    """Drop query strings from uvicorn access-log lines; the path is kept."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) and "?" in args[2]:
            record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
        return True


def install_access_log_redaction(logger_name: str = "uvicorn.access") -> None:
    logger = logging.getLogger(logger_name)
    if not any(isinstance(f, QueryStringRedactingFilter) for f in logger.filters):
        logger.addFilter(QueryStringRedactingFilter())
