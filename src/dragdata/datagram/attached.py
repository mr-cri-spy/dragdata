"""Files attached to a record: a property that holds a signed contract or a photo, not a row of data.

The file goes to private storage. Its words can be searched (attached_text.py), and nothing in it becomes a record, a
link or an answer. The property holds its name with a number, ``contract.pdf [at_...]``, so a filter, a search and an export show which
file it is. The number alone opens nothing: a file is handed out only through a record that says it, to someone who
may see that record and that property. A value written in any other way than by attaching names no file.
"""
from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import db as T
from . import lists
from .storage import ObjectStore, StorageError

log = logging.getLogger("dragdata.datagram")

KIND = "file"
MANY = lists.of(KIND)  # a property that holds several
MOST = 50  # files in one property
MAX_BYTES = 10 * 1024 * 1024  # it passes through the memory of the service
MAX_SHOWN = 5 * 1024 * 1024  # a larger picture is only downloaded
_VALUE = re.compile(r"(.+) \[(at_[0-9a-z]{4,40})\]", re.S)
_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")
F, A = T.attached_files.c, T.assertions.c


class AttachError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


def clean_name(filename: str) -> str:
    """The name of a file as its owner wrote it, in any script, without what a path or the mark around its number uses."""
    last = filename.replace("\\", "/").split("/")[-1]
    return " ".join(re.sub(r'[\x00-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069\[\]"<>|:*?]+', "_", last).split())[-200:] or "file"


def safe_name(filename: str) -> str:
    """For a place in the storage and for a download."""
    return _UNSAFE.sub("_", filename.replace("\\", "/").split("/")[-1]).strip() or "file"


class Held(str):
    """The value for a file that an action was given, while the run that holds it writes it down. Only the run can say this,
    so nobody takes a file that waits for approval by writing its number in a property."""
    run_id: str

    def __new__(cls, v: str, run_id: str) -> Held:
        out = super().__new__(cls, v)
        out.run_id = run_id
        return out


def picture(body: bytes) -> str | None:
    """The kind of a picture that a browser draws and never runs, by its first bytes: a name can say anything. SVG is left
    out, as it can hold a program."""
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/webp" if body[:4] == b"RIFF" and body[8:12] == b"WEBP" else None


def value(name: str, aid: str) -> str:
    return f"{name} [{aid}]"


def number(v: Any) -> str | None:
    """The number of the file that a value names."""
    m = _VALUE.fullmatch(v) if isinstance(v, str) else None
    return m[2] if m else None


def named(v: str) -> str:
    """The name of the file that a value names, without its number."""
    m = _VALUE.fullmatch(v)
    return m[1] if m else v


def holds(kind: str | None) -> bool:
    """Whether a property of this kind holds files."""
    return kind in (KIND, MANY)


def numbers(v: Any) -> list[str]:
    """The number of each file in a property, which holds one or several."""
    return [aid for x in lists.each(v) if (aid := number(x))]


def among(v: Any, now: Any) -> list:
    """What a property for several files holds once this one, or each of these, is added to those it has."""
    before, more = [x for x in lists.each(now) if x not in (None, "")], lists.each(v)
    if len(before) + len(more) > MOST:
        raise AttachError(f"A property holds up to {MOST} files" + (
            f", and this one has {len(before)}. Take some off first" if len(more) > 1 and before else ". Take one off first"), 409)
    return [*before, *more]


def is_held(v: Any) -> bool:
    """Whether a run writes this value down: a file that it holds, or several."""
    return any(isinstance(x, Held) for x in lists.each(v))


def used(conn: Connection, ws: str) -> int:
    """The bytes that attached files, and tables that others send rows to, take of the storage of a workspace."""
    p = T.pushed_tables.c
    files = conn.execute(sa.select(sa.func.coalesce(sa.func.sum(F.size_bytes), 0)).where(
        F.workspace_id == ws, F.deleted_at.is_(None))).scalar()
    return int(files or 0) + int(conn.execute(sa.select(sa.func.coalesce(sa.func.sum(p.bytes), 0)).where(p.workspace_id == ws)).scalar() or 0)


def stored(conn: Connection, ws: str) -> int:
    """All that a workspace stores: files with data, and attached ones."""
    f = T.files.c
    data = conn.execute(sa.select(sa.func.coalesce(sa.func.sum(f.size_bytes), 0)).where(
        f.workspace_id == ws, f.deleted_at.is_(None), f.duplicate_of.is_(None),
        f.status.notin_(["FAILED", "CANCELLED", "CREATED"]))).scalar()
    return int(data or 0) + used(conn, ws)


def said(conn: Connection, oid: str, prop: str, v: Any) -> bool:
    """Whether the record said this in this property at some time, so that an edit may put it back."""
    return any(v in lists.each(x) for x in conn.execute(sa.select(A.value).where(A.object_id == oid, A.property == prop)).scalars())


def problem(conn: Connection, oid: str | None, prop: str, v: Any) -> str | None:
    """Why a value cannot be written by hand, by an action or by an agent. Taking a file off is always possible."""
    if isinstance(v, Held):
        return None if oid and _hand_over(conn, v, oid, prop) else f"The file for {prop} is not there any more"
    if isinstance(v, list):
        return next((why for x in v if (why := problem(conn, oid, prop, x))), None)
    if v is None or v == "" or (oid and said(conn, oid, prop, v)):
        return None
    return f"{prop} holds attached files. Attach one on the page of the record"


# A file for an action is uploaded before the action runs. Until then no record has it: ``object_id`` is blank. A run that
# asked for it holds it under the run's own id, and hands it over to the record once it is applied.
WAITS = timedelta(days=1)  # how long a file that nothing holds is kept


def hold(conn: Connection, ws: str, v: str, run_id: str, name: str, by: str) -> str | None:
    """Keep a file for a run, or say why not. Only the person who uploaded a file can use it, and only once."""
    row = conn.execute(sa.select(T.attached_files).where(
        F.workspace_id == ws, F.id == number(v), F.object_id == "", F.deleted_at.is_(None)).with_for_update()).mappings().first()
    if row is None or row["uploaded_by"] != by or value(row["filename"], row["id"]) != v:
        return "this file was used already or is not there any more. Choose it again"
    # Asked again in the update: SQLite has no locks on rows, and the file could be cleared away since it was read.
    took = conn.execute(T.attached_files.update().where(
        F.id == row["id"], F.object_id == "", F.uploaded_by == by, F.deleted_at.is_(None)).values(object_id=run_id, property=name)).rowcount
    return None if took == 1 else "this file was used already or is not there any more. Choose it again"


async def taken_in(parts: AsyncIterator[bytes], most: int) -> bytes:
    """The file in the body of a request. It is refused as soon as it is too large, whatever its header said."""
    most, buf = min(most, MAX_BYTES), bytearray()
    async for part in parts:
        buf += part
        if len(buf) > most:
            raise AttachError(f"An attached file can have up to {most // (1024 * 1024)} MB", 413)
    if not buf:
        raise AttachError("The file is empty")
    return bytes(buf)


def stored_as(ws: str, aid: str, name: str) -> str:
    return f"ws/{ws}/attached/{aid}/{safe_name(name)}"


def put(engine: Engine, store: ObjectStore, aid: str, key: str, body: bytes) -> None:
    """It is on the list by now, so whatever stops this, nothing is stored that no list knows."""
    try:
        store.write(key, body, "application/octet-stream")
    except (StorageError, OSError) as exc:
        give_up(engine, aid)
        raise AttachError("The file could not be stored. Try again", 502) from exc


def wait_for_action(engine: Engine, store: ObjectStore, ws: str, name: str, body: bytes, by: str, allowed: Callable[[Connection, int], None],
                    tell: Callable[[Connection, str], None]) -> dict:
    """Keep a file until ``by`` asks for an action with it. ``allowed`` looks once more at who sends it and whether there is room."""
    aid = T.new_id("at")
    key = stored_as(ws, aid, name)
    with engine.begin() as conn:
        allowed(conn, len(body))
        keep(conn, ws, aid, "", "", name, body, key, by)
        tell(conn, aid)
    put(engine, store, aid, key, body)
    return {"value": value(name, aid), "filename": name, "size_bytes": len(body)}


def waiting(conn: Connection, ws: str, by: str) -> int:
    """How many files somebody sent that no action holds yet."""
    return int(conn.execute(sa.select(sa.func.count()).where(F.workspace_id == ws, F.object_id == "", F.uploaded_by == by, F.deleted_at.is_(None))).scalar() or 0)


def let_go(conn: Connection, run_id: str) -> None:
    """A run that is refused has no use for its files."""
    conn.execute(T.attached_files.update().where(F.object_id == run_id).values(object_id="", uploaded_by=None))


def _hand_over(conn: Connection, v: Held, oid: str, prop: str) -> bool:
    return conn.execute(T.attached_files.update().where(
        F.id == number(v), F.object_id == v.run_id, F.deleted_at.is_(None)).values(object_id=oid, property=prop)).rowcount == 1


def held(conn: Connection, ws: str, run_id: str, aid: str) -> dict | None:
    """A file that waits with a run for its approval."""
    row = conn.execute(sa.select(T.attached_files).where(
        F.workspace_id == ws, F.id == aid, F.object_id == run_id, F.deleted_at.is_(None))).mappings().first()
    return dict(row) if row else None


def clear_away(engine: Engine, store: ObjectStore, ws: str | None = None) -> None:
    """Delete the files that no run holds: at once if the run was refused, else a day after the upload. One that cannot be
    deleted now stays on the list, and counts for the storage, until it can."""
    refused = sa.select(T.action_runs.c.id).where(T.action_runs.c.status == "rejected")
    nobody = sa.and_(F.deleted_at.is_(None), sa.or_(
        sa.and_(F.object_id == "", sa.or_(F.uploaded_by.is_(None), F.created_at < T.now() - WAITS)), F.object_id.in_(refused)),
                     *([F.workspace_id == ws] if ws else []))
    with engine.connect() as conn:
        ids = list(conn.execute(sa.select(F.id).where(nobody).order_by(sa.func.random()).limit(100)).scalars())
    failed = 0
    for aid in ids:
        with engine.begin() as conn:  # first it is nobody's, in one step, so that no run takes it meanwhile
            if conn.execute(T.attached_files.update().where(nobody, F.id == aid).values(object_id="", uploaded_by=None)).rowcount != 1:
                continue
            key = conn.execute(sa.select(F.storage_key).where(F.id == aid)).scalar_one()
        try:
            store.delete(key)
        except (StorageError, OSError):
            log.warning("a file that no action took could not be deleted yet")
            failed += 1
            if failed == 3:  # the storage does not answer, and somebody may be waiting for this
                return
            continue
        with engine.begin() as conn:
            conn.execute(T.attached_files.update().where(F.id == aid).values(deleted_at=T.now()))


def erase_workspaces(engine: Engine, store: ObjectStore, ws: str | None = None) -> int:
    """Finish the deletion of workspaces: their files first, and what lists them only once the storage has deleted them all.
    Until then the workspace is closed to everybody, and this is tried again every hour. Returns how many files are left."""
    w, left = T.workspaces.c, 0
    with engine.connect() as conn:
        gone = list(conn.execute(sa.select(w.id).where(w.deleted_at.isnot(None), *([w.id == ws] if ws else []))).scalars())
    for x in gone:
        with engine.connect() as conn:
            keys = [k for t in (T.files, T.attached_files) for k in conn.execute(sa.select(t.c.storage_key).where(t.c.workspace_id == x, t.c.storage_key != "")).scalars()]
        failed = 0
        for i, k in enumerate(keys):
            if failed >= 3:  # the storage does not answer
                failed += len(keys) - i
                break
            try:
                store.delete(k)
            except (StorageError, OSError):
                failed += 1
        if failed:
            log.warning("the files of a deleted workspace could not all be deleted yet")
            left += failed
            continue
        with engine.begin() as conn:
            conn.execute(T.workspaces.delete().where(w.id == x))
    return left


def in_turn(conn: Connection, ws: str) -> None:
    """One at a time until the end of the transaction, or two uploads could each find the last bit of room."""
    conn.execute(sa.select(T.workspaces.c.id).where(T.workspaces.c.id == ws).with_for_update(key_share=True))


def room(conn: Connection, ws: str, size: int, quota: int) -> None:
    if size:
        in_turn(conn, ws)
    if stored(conn, ws) + size > quota:
        raise AttachError("The workspace's storage is full. Delete old files to go on", 409)


def keep(conn: Connection, ws: str, aid: str, oid: str, prop: str, name: str, body: bytes, key: str, by: str) -> None:
    conn.execute(T.attached_files.insert().values(
        id=aid, workspace_id=ws, object_id=oid, property=prop, filename=name, size_bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(), storage_key=key, uploaded_by=by, created_at=T.now()))


def put_on(conn: Connection, aid: str, oid: str, prop: str) -> bool:
    """Give a file that is stored now to its record."""
    return conn.execute(T.attached_files.update().where(F.id == aid, F.object_id == "", F.uploaded_by.isnot(None), F.deleted_at.is_(None)).values(
        object_id=oid, property=prop)).rowcount == 1


def give_up(engine: Engine, aid: str) -> None:
    """A file that nothing says after all is deleted with the next clearing away."""
    with engine.begin() as conn:
        conn.execute(T.attached_files.update().where(F.id == aid, F.object_id == "").values(uploaded_by=None))


def renamed(conn: Connection, object_ids: list[str], old: str, new: str) -> None:
    conn.execute(T.attached_files.update().where(F.object_id.in_(object_ids), F.property == old).values(property=new))


def of(conn: Connection, ws: str, oid: str) -> list[dict]:
    """The files that this record has or had, the latest first.

    ``original_object_id`` is where a value was written. It is the record that the file was attached to, also when
    that one is merged into this one. So nobody reaches a file by copying its number into a record of their own."""
    said_here: dict[tuple[str, str, str], bool] = {}
    for a in conn.execute(sa.select(A.property, A.value, A.original_object_id, A.active).where(
            A.workspace_id == ws, A.object_id == oid)):
        for aid in numbers(a.value):
            k = (aid, a.property, a.original_object_id)
            said_here[k] = said_here.get(k, False) or a.active
    out, ids = [], sorted({k[0] for k in said_here})
    active = {(k[0], k[1]) for k, on in said_here.items() if on}
    for i in range(0, len(ids), 500):
        for r in conn.execute(sa.select(T.attached_files).where(F.workspace_id == ws, F.id.in_(ids[i:i + 500]))).mappings():
            if (r["id"], r["property"], r["object_id"]) in said_here:
                out.append({**r, "current": (r["id"], r["property"]) in active})
    return sorted(out, key=lambda r: (r["created_at"], r["id"]), reverse=True)
