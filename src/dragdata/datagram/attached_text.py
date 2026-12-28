"""The words in files that are attached to a record, so that a search finds the contract that says "penalty".

Only the words are read. Nothing in a file becomes a record, a link or an answer, and agents are not given it: a
contract comes from outside, and could say anything. A passage is found by someone who may open the file it is in,
through the record that holds the file now. Files are read one at a time, beside the other work.
"""
from __future__ import annotations

import hashlib
import logging
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import attached, labels
from . import db as T
from .extract import ExtractionError, detect_format
from .search import _like, snippet, terms
from .storage import ObjectStore, StorageError
from .visibility import View

log = logging.getLogger("dragdata.datagram")

FORMATS = {"pdf", "docx", "txt", "md"}
MAX_CHARS = 1_000_000  # of one file, about 400 pages
PASSAGE = 2000  # characters
MOST_FILES = 1000  # that one search looks into
TRIES = 3  # a file that stops the program is not read for ever
AGAIN = timedelta(minutes=10)
F, P, R, A = T.attached_files.c, T.attached_passages.c, T.attached_readings.c, T.assertions.c


def read_one(engine: Engine, store: ObjectStore) -> str | None:
    """Read the next file that a record holds, and say which."""
    old = T.now() - AGAIN
    with engine.begin() as conn:
        row = conn.execute(
            sa.select(F.id, F.workspace_id, F.filename, F.storage_key, F.sha256, R.tries)
            .select_from(T.attached_files.outerjoin(T.attached_readings, R.attached_id == F.id))
            .where(F.deleted_at.is_(None), sa.or_(R.attached_id.is_(None), sa.and_(R.state == "waiting", R.started_at < old)),
                   sa.exists().where(T.objects.c.id == F.object_id))  # not while it waits for an action
            .order_by(F.created_at, F.id).limit(1)).first()
        if row is None:
            return None
        # Written down before it is read. Two programs can pick the same file, and only one goes on.
        if row.tries is None:
            try:
                with conn.begin_nested():
                    conn.execute(T.attached_readings.insert().values(attached_id=row.id, state="waiting", tries=1, started_at=T.now()))
                took = 1
            except sa.exc.IntegrityError:
                took = 0
        else:
            took = conn.execute(T.attached_readings.update().where(R.attached_id == row.id, R.tries == row.tries, R.state == "waiting").values(
                tries=row.tries + 1, started_at=T.now(), **({"state": "failed"} if row.tries >= TRIES else {}))).rowcount
    if took != 1 or (row.tries or 0) >= TRIES:
        return row.id
    fmt = detect_format(row.filename)
    state, found = "other", []
    if fmt in FORMATS:
        try:
            data = store.read(row.storage_key, attached.MAX_BYTES)
        except (StorageError, OSError):
            log.warning("an attached file could not be fetched to read it")
            with engine.begin() as conn:  # again later, as the file is not to blame
                conn.execute(T.attached_readings.update().where(R.attached_id == row.id).values(tries=row.tries or 0))
            return row.id
        try:
            found = passages(fmt, data, row.filename) if hashlib.sha256(data).hexdigest() == row.sha256 else []
            state = "read" if found else "no words"
        except ExtractionError as exc:
            state = "no words" if exc.code == "EMPTY_FILE" else "failed"
        except Exception as exc:  # a file from outside can break a reader in any way
            log.warning("an attached file could not be read: %s", type(exc).__name__)
            state = "failed"
    with engine.begin() as conn:
        # Held, so that a file which is deleted for good meanwhile leaves no words behind.
        there = conn.execute(sa.select(F.id).where(F.id == row.id, F.deleted_at.is_(None)).with_for_update()).first()
        conn.execute(T.attached_passages.delete().where(P.attached_id == row.id))
        for i in range(0, len(found) if there else 0, 500):
            conn.execute(T.attached_passages.insert(), [
                {"attached_id": row.id, "place": i + n, "workspace_id": row.workspace_id, "location": loc, "text": text}
                for n, (loc, text) in enumerate(found[i:i + 500])])
        conn.execute(T.attached_readings.update().where(R.attached_id == row.id).values(state=state))
    return row.id


def passages(fmt: str, data: bytes, filename: str) -> list[tuple[dict, str]]:
    """The words of a file with where they are, up to a limit."""
    from .extract import documents

    if not data:
        return []
    read = {"pdf": documents.extract_pdf, "docx": documents.extract_docx}.get(fmt, documents.extract_text)
    x = read(data, filename, 100_000, **({"tables": False} if fmt == "pdf" else {"every_row": True}))
    parts = [(b.location, b.text) for b in x.blocks]
    for t in x.tables:  # in Markdown the words in a table are nowhere else
        parts += [(t.locations[0] if t.locations else {}, " | ".join(t.columns))] if t.columns else []
        parts += [(loc, " | ".join(str(v) for v in r.values() if v is not None)) for loc, r in zip(t.locations, t.rows)]
    out, room = [], MAX_CHARS
    for loc, text in parts:
        text = text.replace("\x00", " ").encode("utf-8", "replace").decode().strip()[:room]
        room -= len(text)
        for piece in _pieces(text):
            out.append(({k: v for k, v in loc.items() if k != "style"}, piece))
        if room <= 0:
            break
    return out


def _pieces(text: str) -> list[str]:
    """A long text in parts, cut between words."""
    out = []
    while len(text) > PASSAGE:
        at = text.rfind(" ", PASSAGE // 2, PASSAGE)
        at = at if at > 0 else PASSAGE
        out.append(text[:at])
        text = text[at:].strip()
    return [*out, text] if text else out


def forget(conn: Connection, aid: str) -> None:
    conn.execute(T.attached_passages.delete().where(P.attached_id == aid))


def states(conn: Connection, ids: list[str]) -> dict[str, str]:
    """How reading went: read, no words, failed, other (a photo or a table), or waiting."""
    return {aid: state for i in range(0, len(ids), 500)
            for aid, state in conn.execute(sa.select(R.attached_id, R.state).where(R.attached_id.in_(ids[i:i + 500])))}


def find(conn: Connection, ws: str, q: str, view: View, role: str, user_id: str, limit: int) -> list[dict]:
    """Passages with every word, in files that this person may open from the record that holds them now."""
    if labels.closes_unread(conn, ws, role, user_id):  # as for opening one: a label may cover what it says
        return []
    words = terms(q)
    says = sa.and_(P.workspace_id == ws, *(_like(P.text, w) for w in words))
    files = conn.execute(sa.select(F.id, F.object_id, F.property, F.filename).where(
        F.workspace_id == ws, F.deleted_at.is_(None), F.id.in_(sa.select(P.attached_id).where(says)))
        .order_by(F.created_at.desc(), F.id)).mappings().all()
    holder: dict[str, Any] = {}
    for i in range(0, len(files), 500):
        if len(holder) >= MOST_FILES:  # counted after leaving out what they may not open, so that nothing hidden crowds the rest out
            break
        part = {f["id"]: f for f in files[i:i + 500]}
        o = T.objects.c
        for a in conn.execute(sa.select(A.value, A.property, A.original_object_id, o.id, o.title, o.object_type_id, o.properties)
                              .join(T.objects, o.id == A.object_id)
                              .where(A.workspace_id == ws, A.active, o.status == "active", A.original_object_id.in_({f["object_id"] for f in part.values()}))):
            for aid in attached.numbers(a.value):
                f = part.get(aid)
                if f and (f["object_id"], f["property"]) == (a.original_object_id, a.property) and not view.hides(a.object_type_id, a.property) \
                        and aid in attached.numbers((a.properties or {}).get(a.property)):
                    holder[f["id"]] = {"object_id": a.id, "title": a.title, "property": a.property, "filename": f["filename"]}
    if not holder:
        return []
    found = conn.execute(sa.select(P.attached_id, P.place, P.location, P.text).where(says, P.attached_id.in_(holder))
                         .order_by(sa.case((_like(P.text, " ".join(words)), 0), else_=1), sa.func.length(P.text), P.attached_id, P.place).limit(limit))
    return [{**holder[p.attached_id], "id": f"{p.attached_id}-{p.place}", "location": p.location, "text": snippet(p.text, words)} for p in found]
