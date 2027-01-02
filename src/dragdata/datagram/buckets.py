"""Pulls from a bucket: Amazon S3 and the many stores that speak its protocol (Cloudflare R2, Backblaze B2, MinIO).

* **The newest file that fits.** Many systems leave an export under a new name every night, such as ``orders-2026-12-30.csv``.
  A ``*`` in the path stands for the part that changes. It never stands for a ``/``, so files in deeper folders are not taken.
* **Or every file that fits**, for a system that leaves only the new rows each time. The rows of a later file replace earlier ones
  with the same key.
* **Which file it was is said** with every pull, so an export that stopped coming is seen.
* **The secret key never leaves** DataGram: it signs addresses that work for one minute, and they go to no other host, as a
  redirect is not followed. The signing is the one of our own store (``storage``).
"""
from __future__ import annotations

import json
import os
import re
import time
import zlib
from collections.abc import Iterable
from datetime import UTC, datetime

from defusedxml import ElementTree as ET
from defusedxml.common import DefusedXmlException

from . import source_reading as R
from . import sources as S
from .config import Settings
from .storage import S3ObjectStore
from .webhooks import check_url

MAX_LISTS = 20  # of a thousand names each
MAX_FILES = 400  # read together: a year of days, and some
WIDE = 100       # columns that each of the most rows allowed can have. More columns are fine for fewer rows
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


def fits(pieces: list[str], name: str) -> bool:
    """Whether the name is made of the pieces in this order, with anything between two. Piece by piece from the left: the time stays short
    however many there are, which a regular expression does not promise."""
    first, *middle = pieces
    if not middle:
        return name == first
    last, n = middle.pop(), len(first)
    if not name.startswith(first):
        return False
    for piece in middle:
        found = name.find(piece, n)
        if found < 0:
            return False
        n = found + len(piece)
    return len(name) - len(last) >= n and name.endswith(last)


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

    def fitting(self) -> list[str]:
        """The files that fit, the one that was changed last at the end. Of two from the same moment, the later name comes later."""
        parts = [part.split("*") for part in self.c.path.split("/")]
        query = {"list-type": "2", "prefix": self.c.path.split("*")[0]}
        out: list[tuple[datetime, str]] = []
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
                if key.count("/") == len(parts) - 1 and all(map(fits, parts, key.split("/"))):
                    out.append((_moment(e.findtext(f"{space}LastModified") or ""), key))
            token = found.findtext(f"{space}NextContinuationToken") or ""
            if found.findtext(f"{space}IsTruncated") != "true" or not token:
                if not out:
                    raise S.SourceError(f"No file fits {self.c.path}")
                return [key for _, key in sorted(out)]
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


def _kind(key: str) -> tuple[str, bool]:
    """What a file is by its name, and whether it is packed."""
    name, ext = os.path.splitext(key.lower())
    packed = ext == ".gz"
    ext = (os.path.splitext(name)[1] if packed else ext).lstrip(".")
    if ext not in _FORMATS:
        raise S.SourceError(f"{key} is not a CSV, JSON, Excel or Parquet file by its name")
    return ext, packed


def read(c: S.Bucket, secret: str, settings: Settings, opener: S.Opener | None = None) -> tuple[bytes, str]:
    store, most = _Store(c, secret, opener), settings.max_file_bytes
    keys = store.fitting() if "*" in c.path else [c.path]
    if not c.every_file:
        del keys[:-1]
    if len(keys) > MAX_FILES:
        raise S.SourceError(f"{len(keys):,} files fit {c.path}, and at most {MAX_FILES} can be read together. Write more of the path before the *")
    c._file, c._files = keys[-1], len(keys)
    kinds = [_kind(key) for key in keys]  # before any of them is fetched

    def one(key: str, packed: bool) -> bytes:
        body = store.get(key, {}, most)
        return _unpacked(body, most) if packed else body
    if not c.every_file:
        return one(keys[0], kinds[0][1]), kinds[0][0]
    return _together(c, settings, ((key, one(key, packed), ext) for key, (ext, packed) in zip(keys, kinds))), "json"


def _together(c: S.Bucket | S.Mail | S.Sftp | S.Folder, settings: Settings, files: Iterable[tuple[str, bytes, str]]) -> bytes:
    """The rows of all files, those of the oldest first. A row with the same key as an earlier one takes its place.

    They are written as JSON: in a CSV file a row without a key could be taken for the totals of those above it, and a file whose
    columns are all its own would make every other row longer."""
    names: dict[str, None] = {}  # every column that a file has, in the order they came
    rows: dict[tuple[str, ...] | int, dict[str, str]] = {}
    size = 0
    for file, body, ext in files:
        size += len(body)
        if size > settings.max_file_bytes:
            raise S.SourceError(f"The files are larger than {settings.max_file_bytes // (1024 * 1024)} MB together")
        if not body.strip():
            continue  # a day without rows
        try:
            t = S._table(body, ext, settings, whole=True)
        except S.SourceError as exc:
            raise S.SourceError(f"{file}: {exc}") from exc
        if missing := next((k for k in c.key if k not in t.columns), None):
            raise S.SourceError(f"{file} has no column {missing}, which tells the rows apart")
        if names and not names.keys() & set(t.columns):
            raise S.SourceError(f"{file} has none of the columns of the files before it")
        names |= dict.fromkeys(t.columns)
        for r in t.rows:
            row = {n: R._text(r.get(n)) for n in t.columns}
            key = tuple(row[k].strip() for k in c.key)
            rows[key if any(key) else len(rows)] = row
        if len(rows) > settings.max_rows_per_file:
            raise S.SourceError(f"The files have more than {settings.max_rows_per_file:,} rows together")
        if len(rows) * len(names) > settings.max_rows_per_file * WIDE:  # every row gets every column when the table is loaded
            raise S.SourceError(f"{len(rows):,} rows with {len(names):,} different columns are too many together. Do all of these files hold the same table?")
    if not names:
        raise S.SourceError("The files hold no table")
    out = bytearray()
    for r in rows.values():
        out += (b",\n" if out else b"[") + json.dumps(r if out else {n: r.get(n, "") for n in names}, ensure_ascii=False).encode(errors="replace")
        if len(out) > settings.max_file_bytes:
            raise S.SourceError(f"The files are larger than {settings.max_file_bytes // (1024 * 1024)} MB together")
    return bytes(out + b"]\n")
