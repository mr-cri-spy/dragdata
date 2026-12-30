"""Pulls from a bucket: Amazon S3 and the many stores that speak its protocol (Cloudflare R2, Backblaze B2, MinIO).

* **The newest file that fits.** Many systems leave an export under a new name every night, such as ``orders-2026-12-30.csv``.
  A ``*`` in the path stands for the part that changes. It never stands for a ``/``, so files in deeper folders are not taken.
* **Which file it was is said** with every pull, so an export that stopped coming is seen.
* **The secret key never leaves** DataGram: it signs addresses that work for one minute, and they go to no other host, as a
  redirect is not followed. The signing is the one of our own store (``storage``).
"""
from __future__ import annotations

import os
import re
import time
import zlib
from datetime import UTC, datetime

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from . import sources as S
from .config import Settings
from .storage import S3ObjectStore
from .webhooks import check_url

MAX_LISTS = 20  # of a thousand names each
_FORMATS = ("csv", "json", "jsonl", "xlsx", "xls", "parquet")
_HOST = re.compile(r"^s3[.-]([a-z]{2,}-[a-z0-9-]*[0-9])\.")  # s3.ap-south-1.amazonaws.com, s3.us-west-004.backblazeb2.com


def region_of(c: S.Bucket) -> str:
    """What the signature has to name. Most stores have it in their address."""
    host = S.host_of(c)
    if c.region:
        return c.region
    if m := _HOST.match(host):
        return m[1]
    return "auto" if host.endswith(".r2.cloudflarestorage.com") else "us-east-1"


def _xml(body: bytes) -> dict[str, str]:
    """The parts of a refusal. Not every store explains itself."""
    try:
        return {e.tag.rpartition("}")[2]: (e.text or "").strip()[:200] for e in ET.fromstring(body)}
    except (ET.ParseError, DefusedXmlException, ValueError):
        return {}


def _refused(c: S.Bucket, status: int, body: bytes) -> S.SourceError:
    said = _xml(body)
    code, region = said.get("Code", ""), said.get("Region", "")
    if code == "NoSuchBucket":
        return S.SourceError(f"There is no bucket {c.bucket} at this address")
    if code == "NoSuchKey":
        return S.SourceError(f"There is no file {c.path} in the bucket")
    if code == "InvalidAccessKeyId":
        return S.SourceError("The store does not know this access key ID")
    if code == "SignatureDoesNotMatch":
        return S.SourceError("The secret key does not belong to the access key ID, or the region is another one")
    if region and region != region_of(c):
        return S.SourceError(f"The bucket is in the region {region}, not {region_of(c)}")
    if status in (301, 307, 308) and said.get("Endpoint"):
        return S.SourceError(f"The bucket is at another address: {said['Endpoint']}")
    if status == 403:
        if "*" in c.path:
            return S.SourceError("The store refused this key. It must be allowed to list the files of the bucket and to read them")
        return S.SourceError("The store refused this key for this file, or there is no such file")
    return S.SourceError(f"The store answered {status}{f' ({code})' if code else ''}")


def _moment(text: str) -> datetime:
    try:
        return datetime.fromisoformat(text).astimezone(UTC)
    except ValueError as exc:
        raise S.SourceError("The store did not say when its files were changed") from exc


class _Store:
    """One pull, which has the time of one."""

    def __init__(self, c: S.Bucket, secret: str, opener: S.Opener | None) -> None:
        if not secret:
            raise S.SourceError("Give the secret key too")
        self.c, self.opener, self.end = c, opener, time.monotonic() + S.MAX_SECONDS
        self.signs = S3ObjectStore(c.url, region_of(c), c.bucket, c.user, secret)

    def get(self, key: str, query: dict[str, str], max_bytes: int) -> bytes:
        left = self.end - time.monotonic()
        if left <= 0:
            raise S.SourceError(f"The other system took longer than {S.MAX_SECONDS // 60} minutes")
        status, _, body = S.get(check_url(self.signs._presign("GET", key, 60, query)), {}, max_bytes, self.opener, left)
        if status != 200:
            raise _refused(self.c, status, body)
        return body

    def newest(self) -> str:
        """The file that was changed last among those that fit. Of two from the same moment, the later name."""
        fits = re.compile("[^/]*".join(map(re.escape, self.c.path.split("*"))))
        query = {"list-type": "2", "prefix": self.c.path.split("*")[0]}
        best: tuple[datetime, str] | None = None
        for _ in range(MAX_LISTS):
            try:
                found = ET.fromstring(self.get("", query, 10_000_000))
            except (ET.ParseError, DefusedXmlException) as exc:
                raise S.SourceError("The store did not answer with a list of files. Check the address") from exc
            space = found.tag.rpartition("}")[0] + "}" if found.tag.startswith("{") else ""
            if found.tag != f"{space}ListBucketResult":
                raise S.SourceError("The store did not answer with a list of files. Check the address")
            for e in found.iter(f"{space}Contents"):
                key = e.findtext(f"{space}Key") or ""
                if fits.fullmatch(key):
                    this = _moment(e.findtext(f"{space}LastModified") or ""), key
                    best = this if best is None else max(best, this)
            token = found.findtext(f"{space}NextContinuationToken") or ""
            if found.findtext(f"{space}IsTruncated") != "true" or not token:
                if best is None:
                    raise S.SourceError(f"No file fits {self.c.path}")
                return best[1]
            query["continuation-token"] = token
        raise S.SourceError(f"More than {MAX_LISTS * 1000:,} files begin with {query['prefix'] or 'anything'}. Write more of the path before the *")


def _unpacked(body: bytes, max_bytes: int) -> bytes:
    """A .gz file, without ever unpacking more than is allowed."""
    out, rest = b"", body
    try:
        while rest:  # a file can be several, one after another
            d = zlib.decompressobj(wbits=31)
            out += d.decompress(rest, max_bytes + 1 - len(out))
            if len(out) > max_bytes:
                raise S.SourceError(f"The unpacked file is larger than {max_bytes // (1024 * 1024)} MB")
            if not d.eof:
                raise S.SourceError("The .gz file is not complete")
            rest = d.unused_data
    except zlib.error as exc:
        raise S.SourceError("The .gz file could not be unpacked") from exc
    return out


def read(c: S.Bucket, secret: str, settings: Settings, opener: S.Opener | None = None) -> tuple[bytes, str]:
    store = _Store(c, secret, opener)
    c._file = key = store.newest() if "*" in c.path else c.path
    name, ext = os.path.splitext(key.lower())
    packed = ext == ".gz"
    ext = (os.path.splitext(name)[1] if packed else ext).lstrip(".")
    if ext not in _FORMATS:
        raise S.SourceError(f"{key} is not a CSV, JSON, Excel or Parquet file by its name")
    body = store.get(key, {}, settings.max_file_bytes)
    return (_unpacked(body, settings.max_file_bytes) if packed else body), ext
