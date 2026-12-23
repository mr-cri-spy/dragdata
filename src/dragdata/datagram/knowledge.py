"""When a value stopped counting, so that an earlier state of what DataGram knew can be read back.

A value is known from the moment it was stored. It stops counting when a person corrects it, when a check
withdraws it, or when its file is replaced, and an undo brings it back. Those moments are kept in
``knowledge_gaps``: one row per value, or one for a whole file. Every change of ``active`` goes through here.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T

A, Q = T.assertions.c, T.knowledge_gaps.c


def _parts(ids: Iterable[str], size: int = 500) -> list[list[str]]:
    listed = sorted(ids)
    return [listed[i:i + size] for i in range(0, len(listed), size)]


def stop(conn: Connection, ws: str, *which: sa.ColumnElement[bool]) -> list[str]:
    """The matching values no longer count. Returns the ones that did until now."""
    ids = list(conn.execute(sa.select(A.id).where(A.workspace_id == ws, A.active.is_(True), *which)).scalars())
    now = T.now()
    for part in _parts(ids):
        conn.execute(T.assertions.update().where(A.id.in_(part)).values(active=False))
        conn.execute(T.knowledge_gaps.insert(), [
            {"id": T.new_id("kg"), "workspace_id": ws, "assertion_id": i, "since": now} for i in part])
    return ids


def resume(conn: Connection, ws: str, ids: Sequence[str]) -> None:
    """These values count again, except those whose file was replaced in the meantime."""
    gone = sa.select(Q.file_id).where(Q.workspace_id == ws, Q.file_id.is_not(None))
    for part in _parts(ids):
        back = list(conn.execute(sa.select(A.id).where(
            A.workspace_id == ws, A.id.in_(part), sa.or_(A.file_id.is_(None), A.file_id.notin_(gone)))).scalars())
        conn.execute(T.assertions.update().where(A.id.in_(back)).values(active=True))
        conn.execute(T.knowledge_gaps.update().where(Q.assertion_id.in_(back), Q.until.is_(None)).values(until=T.now()))


def overwritten(conn: Connection, ws: str, ids: Sequence[str]) -> None:
    """The stored value of these is about to change in place, so what they said until now is lost."""
    for part in _parts(ids):
        born = conn.execute(sa.select(A.id, A.created_at).where(A.id.in_(part))).all()
        conn.execute(T.knowledge_gaps.delete().where(Q.assertion_id.in_(part)))
        conn.execute(T.knowledge_gaps.insert(), [
            {"id": T.new_id("kg"), "workspace_id": ws, "assertion_id": r.id, "since": r.created_at, "until": T.now(),
             "lost": True} for r in born])


def file_replaced(conn: Connection, ws: str, file_id: str) -> None:
    conn.execute(T.assertions.update().where(A.file_id == file_id).values(active=False))
    conn.execute(T.knowledge_gaps.insert().values(id=T.new_id("kg"), workspace_id=ws, file_id=file_id, since=T.now()))


def file_forgotten(conn: Connection, file_id: str) -> None:
    """A file is deleted or read again. What it said before is deleted too, so nothing is left to date."""
    conn.execute(T.knowledge_gaps.delete().where(Q.file_id == file_id))


def known_at(conn: Connection, oid: str, at: datetime) -> tuple[list[Any], bool]:
    """The values that counted for an object at a moment, oldest first, and whether some cannot be placed.

    A value cannot be placed when it was retired before DataGram kept the moment, was overwritten, or comes
    from a file that has been read again since."""
    m = T.merges.c
    theirs, borrowed = set(), set()  # values that a merge brought to this object, but not at that moment, and the reverse
    for r in conn.execute(sa.select(m.undo, m.created_at, m.undone_at).where(m.survivor_id == oid)):
        joined = T.aware(r.created_at) <= at and (r.undone_at is None or T.aware(r.undone_at) > at)
        if joined and r.undone_at is not None:
            borrowed.update(r.undo.get("assertions", []))
        elif not joined and r.undone_at is None:
            theirs.update(r.undo.get("assertions", []))
    query = sa.select(T.assertions, T.files.c.filename, T.files.c.created_at.label("file_since")).select_from(
        T.assertions.outerjoin(T.files, T.files.c.id == A.file_id))
    rows: list[Any] = [r for r in conn.execute(query.where(A.object_id == oid)).mappings() if r["id"] not in theirs]
    for part in _parts(borrowed - {r["id"] for r in rows}):
        rows += conn.execute(query.where(A.id.in_(part))).mappings().all()
    gaps: dict[str, list] = defaultdict(list)
    for column, ids in ((Q.assertion_id, {r["id"] for r in rows}), (Q.file_id, {r["file_id"] for r in rows} - {None})):
        for part in _parts(ids):
            for g in conn.execute(sa.select(T.knowledge_gaps, column.label("of")).where(column.in_(part))):
                gaps[g.of].append(g)
    known, unsure = [], False
    for r in rows:
        mine = gaps[r["id"]] + gaps[r["file_id"]] if r["file_id"] else gaps[r["id"]]
        if T.aware(r["created_at"]) > at:
            unsure |= r["file_since"] is not None and T.aware(r["file_since"]) <= at  # read again since
        elif quiet := [g for g in mine if T.aware(g.since) <= at and (g.until is None or T.aware(g.until) > at)]:
            unsure |= any(g.lost for g in quiet)
        elif not r["active"] and not any(g.until is None for g in mine):
            unsure = True
        else:
            known.append(r)
    return sorted(known, key=lambda r: (T.aware(r["created_at"]), r["id"])), unsure
