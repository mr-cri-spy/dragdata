"""Private object storage behind short-lived signed URLs.

Two backends share one contract:

- ``S3ObjectStore`` signs AWS Signature V4 query-string URLs for any S3-compatible service
  (Neon Object Storage, Cloudflare R2, MinIO, AWS S3). Browsers upload straight to the bucket
  with a presigned PUT, so large files never pass through the API's JSON body limit.
- ``LocalObjectStore`` keeps objects on local disk for development and tests. Its "presigned"
  URL points at an API route that verifies an HMAC token, the same way a bucket verifies a
  signature.

The server never trusts a client's claim that an upload succeeded: ``finalize`` reads the
object back, checks size and SHA-256, and only then queues processing.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class StorageError(RuntimeError):
    pass


@dataclass(frozen=True)
class SignedRequest:
    method: str
    url: str
    headers: dict[str, str]
    expires_in: int


class ObjectStore(Protocol):
    backend: str

    def presign_put(self, key: str, content_type: str, expires_in: int = 600) -> SignedRequest: ...
    def presign_get(self, key: str, filename: str, expires_in: int = 120) -> SignedRequest: ...
    def read(self, key: str, max_bytes: int) -> bytes: ...
    def delete(self, key: str) -> None: ...
    def write(self, key: str, data: bytes, content_type: str) -> None: ...
    def health(self) -> dict: ...


# ---------------------------------------------------------------------------
# AWS Signature Version 4 (query-string) for S3-compatible stores
# ---------------------------------------------------------------------------

def _hmac(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode("utf-8"), hashlib.sha256).digest()


def _quote(value: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(value, safe=safe)


class S3ObjectStore:
    backend = "s3"

    def __init__(self, endpoint: str, region: str, bucket: str, access_key: str, secret_key: str) -> None:
        if not (endpoint and bucket and access_key and secret_key):
            raise StorageError("S3 storage needs endpoint, bucket, access key and secret key")
        parsed = urllib.parse.urlparse(endpoint)
        if parsed.scheme != "https":
            raise StorageError("The S3 endpoint must use https")
        self.endpoint = endpoint.rstrip("/")
        self.host = parsed.netloc
        self.region = region
        self.bucket = bucket
        self._access = access_key
        self._secret = secret_key

    def _presign(self, method: str, key: str, expires_in: int, extra_query: dict[str, str] | None = None,
                 when: dt.datetime | None = None) -> str:
        when = when or dt.datetime.now(dt.UTC)
        amz_date = when.strftime("%Y%m%dT%H%M%SZ")
        date = when.strftime("%Y%m%d")
        scope = f"{date}/{self.region}/s3/aws4_request"
        # Path-style addressing (Neon, R2, MinIO); an empty bucket means a virtual-hosted endpoint.
        path = (f"/{_quote(self.bucket)}" if self.bucket else "") + f"/{_quote(key, safe='-_.~/')}"
        query = {
            "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
            "X-Amz-Credential": f"{self._access}/{scope}",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": str(expires_in),
            "X-Amz-SignedHeaders": "host",
            **(extra_query or {}),
        }
        canonical_query = "&".join(f"{_quote(k)}={_quote(v)}" for k, v in sorted(query.items()))
        canonical = "\n".join([method, path, canonical_query, f"host:{self.host}\n", "host", "UNSIGNED-PAYLOAD"])
        to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                             hashlib.sha256(canonical.encode()).hexdigest()])
        k = _hmac(("AWS4" + self._secret).encode(), date)
        for part in (self.region, "s3", "aws4_request"):
            k = _hmac(k, part)
        signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
        return f"{self.endpoint}{path}?{canonical_query}&X-Amz-Signature={signature}"

    def presign_put(self, key: str, content_type: str, expires_in: int = 600) -> SignedRequest:
        return SignedRequest("PUT", self._presign("PUT", key, expires_in), {}, expires_in)

    def presign_get(self, key: str, filename: str, expires_in: int = 120) -> SignedRequest:
        disposition = f"attachment; filename=\"{_safe_header_filename(filename)}\""
        url = self._presign("GET", key, expires_in, {"response-content-disposition": disposition})
        return SignedRequest("GET", url, {}, expires_in)

    def _call(self, method: str, key: str, data: bytes | None = None, max_bytes: int | None = None) -> bytes:
        url = self._presign(method, key, 60)
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Length", str(len(data)))
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - https enforced
                if max_bytes is None:
                    return resp.read()
                body = resp.read(max_bytes + 1)
                if len(body) > max_bytes:
                    raise StorageError("Stored object is larger than allowed")
                return body
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise FileNotFoundError(key) from exc
            raise StorageError(f"Object storage returned HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise StorageError(f"Object storage unreachable: {exc.reason}") from exc

    def read(self, key: str, max_bytes: int) -> bytes:
        return self._call("GET", key, max_bytes=max_bytes)

    def write(self, key: str, data: bytes, content_type: str) -> None:
        self._call("PUT", key, data=data)

    def delete(self, key: str) -> None:
        try:
            self._call("DELETE", key)
        except FileNotFoundError:
            pass

    def health(self) -> dict:
        return {"backend": self.backend, "bucket": self.bucket, "endpoint_host": self.host}


def _safe_header_filename(name: str) -> str:
    return "".join(c if c.isalnum() or c in "._- " else "_" for c in name)[:150] or "download"


# ---------------------------------------------------------------------------
# Local development store
# ---------------------------------------------------------------------------

_PLAIN = re.compile(r"(?!(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$))[^<>:\"\\|?*\x00-\x1f]{1,100}(?<![. ])", re.I)


def for_windows(key: str) -> str:
    """The same place under a name that Windows takes. There a colon, as in ``Orders: 2026``, would put the file inside another one."""
    return "/".join(p if _PLAIN.fullmatch(p) else f"{hashlib.sha256(p.encode()).hexdigest()[:40]}.file" for p in key.split("/"))


class LocalObjectStore:
    backend = "local"

    def __init__(self, root: Path, secret: str, url_prefix: str = "/api/dg/local-store") -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._secret = secret.encode()
        self.url_prefix = url_prefix

    def _path(self, key: str) -> Path:
        path = (self.root / (for_windows(key) if os.name == "nt" else key)).resolve()
        if self.root not in path.parents:
            raise StorageError("Invalid object key")
        return path

    def _token(self, payload: dict) -> str:
        body = base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        sig = hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()
        return f"{body}.{sig}"

    def verify_token(self, token: str, method: str) -> dict:
        try:
            body, sig = token.rsplit(".", 1)
        except ValueError as exc:
            raise StorageError("Malformed token") from exc
        expected = hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            raise StorageError("Invalid signature")
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if payload.get("m") != method or payload.get("exp", 0) < time.time():
            raise StorageError("Expired or wrong method")
        return payload

    def presign_put(self, key: str, content_type: str, expires_in: int = 600) -> SignedRequest:
        token = self._token({"k": key, "m": "PUT", "exp": int(time.time()) + expires_in})
        return SignedRequest("PUT", f"{self.url_prefix}/{token}", {}, expires_in)

    def presign_get(self, key: str, filename: str, expires_in: int = 120) -> SignedRequest:
        token = self._token({"k": key, "m": "GET", "f": filename, "exp": int(time.time()) + expires_in})
        return SignedRequest("GET", f"{self.url_prefix}/{token}", {}, expires_in)

    def read(self, key: str, max_bytes: int) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise FileNotFoundError(key)
        if path.stat().st_size > max_bytes:
            raise StorageError("Stored object is larger than allowed")
        return path.read_bytes()

    def write(self, key: str, data: bytes, content_type: str = "") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)

    def delete(self, key: str) -> None:
        path = self._path(key)
        if path.exists():
            path.unlink()

    def health(self) -> dict:
        return {"backend": self.backend, "durable": False,
                "note": "On the disk of this computer, and as safe as that. On a host that forgets its disk, use DATAGRAM_STORAGE=s3."}
