"""Request-body size guard for the public demonstrator.

Starlette buffers a whole request body before JSON parsing, and uvicorn sets no
body limit. Without a cap, one large POST can exhaust the memory of a small
instance: a 200 MB JSON body raised the local server's resident memory from
about 75 MB to about 690 MB, more than a 512 MB free-tier instance has.

The largest legitimate body for this API (50 synthetic documents) is a few
kilobytes, so the default cap of 64 KiB leaves ample headroom.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping

from starlette.exceptions import HTTPException

DEFAULT_MAX_BODY_BYTES = 64 * 1024
ENV_VAR = "DRAGDATA_MAX_BODY_BYTES"


def max_body_bytes_from_env(environ: Mapping[str, str] = os.environ) -> int:
    """Read the cap from ``DRAGDATA_MAX_BODY_BYTES``; invalid values fail at startup."""
    raw = environ.get(ENV_VAR, "").strip()
    if not raw:
        return DEFAULT_MAX_BODY_BYTES
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{ENV_VAR} must be a positive integer number of bytes") from exc
    if value <= 0:
        raise ValueError(f"{ENV_VAR} must be a positive integer number of bytes")
    return value


class BodyTooLarge(HTTPException):
    """Raised from ``receive`` when a streamed body passes the cap.

    It subclasses Starlette's HTTPException so FastAPI re-raises it instead of
    reporting a generic 400 body-parsing error.
    """

    def __init__(self, max_bytes: int) -> None:
        super().__init__(status_code=413, detail=f"Request body exceeds {max_bytes} bytes")


class BodySizeLimitMiddleware:
    """Refuse request bodies larger than ``max_bytes`` with HTTP 413.

    A declared ``Content-Length`` above the cap is refused before any body is
    read. Bodies without a length (chunked uploads) are counted as they arrive
    and refused as soon as they pass the cap, so they are never fully buffered.
    """

    def __init__(self, app, max_bytes: int = DEFAULT_MAX_BODY_BYTES,
                 path_limits: Mapping[str, int] | None = None) -> None:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self.app = app
        self.max_bytes = max_bytes
        # Explicit, larger caps for named path prefixes only (DataGram's signed local-storage
        # upload route). Every other route keeps the default cap.
        # A "*" stands for one part of the path, such as the id of a workspace.
        self.path_limits = [(re.compile("[^/]+".join(re.escape(part) for part in prefix.split("*"))), limit)
                            for prefix, limit in (path_limits or {}).items()]

    def _limit_for(self, path: str) -> int:
        for prefix, limit in self.path_limits:
            if prefix.match(path):
                return limit
        return self.max_bytes

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        max_bytes = self._limit_for(scope.get("path", ""))

        for name, value in scope.get("headers", ()):
            if name == b"content-length":
                try:
                    declared = int(value)
                except ValueError:
                    declared = None
                if declared is None or declared < 0:
                    await _send_json(send, 400, "Invalid Content-Length header")
                    return
                if declared > max_bytes:
                    await _send_json(send, 413, BodyTooLarge(max_bytes).detail)
                    return

        received = 0
        response_started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise BodyTooLarge(max_bytes)
            return message

        async def tracking_send(message) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except BodyTooLarge as exc:
            # FastAPI routes turn this into a 413 themselves; this covers anything else.
            if not response_started:
                await _send_json(send, 413, exc.detail)


async def _send_json(send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}, separators=(",", ":")).encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"connection", b"close"),
        ],
    })
    await send({"type": "http.response.body", "body": body})
