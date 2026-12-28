"""Files attached to a record: a property that holds a signed contract or a photo, not a row of data.

The file goes to private storage and is never read, so nothing in it becomes a record, a link or an answer. The
property holds its name with a number, ``contract.pdf [at_...]``, so a filter, a search and an export show which
file it is. The number alone opens nothing: a file is handed out only through a record that says it, to someone who
may see that record and that property. A value written in any other way than by attaching names no file.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T

KIND = "file"
MAX_BYTES = 10 * 1024 * 1024  # it passes through the memory of the service
_VALUE = re.compile(r"(.+) \[(at_[0-9a-z]{4,40})\]", re.S)
F, A = T.attached_files.c, T.assertions.c


class AttachError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def clean_name(filename: str) -> str:
    """The name of a file as its owner wrote it, in any script, without what a path or the mark around its number uses."""
    last = filename.replace("\\", "/").split("/")[-1]
    return " ".join(re.sub(r'[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069\[\]"<>|:*?]+', "_", last).split())[-200:] or "file"


def value(name: str, aid: str) -> str:
    return f"{name} [{aid}]"


def number(v: Any) -> str | None:
    """The number of the file that a value names."""
    m = _VALUE.fullmatch(v) if isinstance(v, str) else None
    return m[2] if m else None


def used(conn: Connection, ws: str) -> int:
    """The bytes that attached files take of the storage of a workspace."""
    return int(conn.execute(sa.select(sa.func.coalesce(sa.func.sum(F.size_bytes), 0)).where(
        F.workspace_id == ws, F.deleted_at.is_(None))).scalar() or 0)


def stored(conn: Connection, ws: str) -> int:
    """All that a workspace stores: files with data, and attached ones."""
    f = T.files.c
    data = conn.execute(sa.select(sa.func.coalesce(sa.func.sum(f.size_bytes), 0)).where(
        f.workspace_id == ws, f.deleted_at.is_(None), f.duplicate_of.is_(None),
        f.status.notin_(["FAILED", "CANCELLED", "CREATED"]))).scalar()
    return int(data or 0) + used(conn, ws)


def said(conn: Connection, oid: str, prop: str, v: Any) -> bool:
    """Whether the record said this in this property at some time, so that an edit may put it back."""
    return any(x == v for x in conn.execute(sa.select(A.value).where(A.object_id == oid, A.property == prop)).scalars())


def problem(conn: Connection, oid: str | None, prop: str, v: Any) -> str | None:
    """Why a value cannot be written by hand, by an action or by an agent. Taking a file off is always possible."""
    if v is None or v == "" or (oid and said(conn, oid, prop, v)):
        return None
    return f"{prop} holds an attached file. Attach one on the page of the record"


def room(conn: Connection, ws: str, size: int, quota: int) -> None:
    if stored(conn, ws) + size > quota:
        raise AttachError("The workspace's storage is full. Delete old files to go on", 409)


def keep(conn: Connection, ws: str, aid: str, oid: str, prop: str, name: str, body: bytes, key: str, by: str) -> None:
    conn.execute(T.attached_files.insert().values(
        id=aid, workspace_id=ws, object_id=oid, property=prop, filename=name, size_bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(), storage_key=key, uploaded_by=by, created_at=T.now()))


def renamed(conn: Connection, object_ids: list[str], old: str, new: str) -> None:
    conn.execute(T.attached_files.update().where(F.object_id.in_(object_ids), F.property == old).values(property=new))


def of(conn: Connection, ws: str, oid: str) -> list[dict]:
    """The files that this record has or had, the latest first.

    ``original_object_id`` is where a value was written. It is the record that the file was attached to, also when
    that one is merged into this one. So nobody reaches a file by copying its number into a record of their own."""
    said_here: dict[tuple[str, str, str], bool] = {}
    for a in conn.execute(sa.select(A.property, A.value, A.original_object_id, A.active).where(
            A.workspace_id == ws, A.object_id == oid)):
        if aid := number(a.value):
            k = (aid, a.property, a.original_object_id)
            said_here[k] = said_here.get(k, False) or a.active
    out, ids = [], sorted({k[0] for k in said_here})
    active = {(k[0], k[1]) for k, on in said_here.items() if on}
    for i in range(0, len(ids), 500):
        for r in conn.execute(sa.select(T.attached_files).where(F.workspace_id == ws, F.id.in_(ids[i:i + 500]))).mappings():
            if (r["id"], r["property"], r["object_id"]) in said_here:
                out.append({**r, "current": (r["id"], r["property"]) in active})
    return sorted(out, key=lambda r: (r["created_at"], r["id"]), reverse=True)
