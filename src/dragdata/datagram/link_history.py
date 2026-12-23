"""What a link was before it changed, so that the links of an earlier day can be read back.

Every change of a stored link calls ``changing`` first. That keeps the link as it is, with the moment until
which it was so. The past is asked about in whole days, so only a state that lasted past midnight (UTC) is
kept: a link that changes ten times in a day costs one row. When a file only adds to what supports a link,
the row holds the number of items instead of a copy of them.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime, time
from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T

K, S = T.links.c, T.link_states.c


def _parts(ids: Iterable[str], size: int = 500) -> list[list[str]]:
    listed = sorted(ids)
    return [listed[i:i + size] for i in range(0, len(listed), size)]


def changing(conn: Connection, *which: sa.ColumnElement[bool], adding: bool = False, going: bool = False) -> None:
    """The matching links are about to change. ``adding`` when their evidence only gets longer, ``going`` when they are
    deleted, so that nothing else will tell that they were ever there."""
    now = T.now()
    midnight = datetime.combine(now.date(), time.min, now.tzinfo)
    today = sa.exists().where(S.link_id == K.id, S.until >= midnight)
    settled: sa.ColumnElement[bool] = sa.true() if going else K.updated_at < midnight
    if not adding:  # a row of today may count on evidence that is about to go
        settled = sa.or_(settled, today.where(S.first.is_not(None)))
    # Once today has a full row, it says how the day began. A merge does not touch a link's dates, so they cannot tell.
    rows = conn.execute(sa.select(T.links).where(settled, ~today.where(S.first.is_(None)), *which)).all()
    for i in range(0, len(rows), 1000):
        conn.execute(T.link_states.insert(), [{
            "id": T.new_id("ls"), "workspace_id": r.workspace_id, "link_id": r.id, "link_type_id": r.link_type_id,
            "source_id": r.source_id, "target_id": r.target_id, "status": r.status,
            "made": r.created_at, "since": r.updated_at, "until": now,
            "evidence": [] if adding else r.evidence, "first": len(r.evidence or []) if adding else None}
            for r in rows[i:i + 1000]])


def changing_ids(conn: Connection, ids: Iterable[str], adding: bool = False) -> None:
    for part in _parts(set(ids)):
        changing(conn, K.id.in_(part), adding=adding)


def file_forgotten(conn: Connection, ws: str, file_id: str) -> None:
    """A file is deleted or read again: drop what it said about links, and remember only that it said something."""
    for r in conn.execute(sa.select(S.id, S.evidence).where(
            S.workspace_id == ws, sa.cast(T.link_states.c.evidence, sa.Text).contains(file_id, autoescape=True))
            .order_by(S.id).with_for_update()).all():  # locked, as another file of the same row may be going too
        conn.execute(T.link_states.update().where(S.id == r.id).values(evidence=[
            {"file_id": file_id, "gone": True} if e.get("file_id") == file_id else e for e in r.evidence]))


def links_at(conn: Connection, ws: str, oid: str, at: datetime) -> tuple[list[Any], bool]:
    """The links of an object that counted at a moment, and whether some cannot be placed.

    A link cannot be placed when it changed before DataGram kept its states, or when a file behind it has been
    read again since."""
    mine = sa.or_(S.source_id == oid, S.target_id == oid)
    ids = set(conn.execute(sa.select(S.link_id).where(S.workspace_id == ws, mine, S.until > at)).scalars())
    ids |= set(conn.execute(sa.select(K.id).where(K.workspace_id == ws, sa.or_(K.source_id == oid, K.target_id == oid))).scalars())
    moved = _moved_later(conn, ws, oid, at)
    later: dict[str, list] = defaultdict(list)
    current: dict[str, Any] = {}
    for part in _parts(ids | set(moved)):
        for r in conn.execute(sa.select(T.link_states).where(S.link_id.in_(part), S.until > at).order_by(S.until, S.id)):
            later[r.link_id].append(r)
        current |= {r.id: r for r in conn.execute(sa.select(T.links).where(K.id.in_(part)))}
    unsure, out = False, []
    for i in ids | set(moved):
        now, evidence, state = current.get(i), None, None
        if now is not None:
            state, evidence = now, now.evidence
        for r in reversed(later[i]):
            state, evidence = r, r.evidence if r.first is None else (evidence or [])[:r.first]
        if state is None or T.aware(state.created_at if state is now else state.made) > at:
            continue
        began = T.aware(state.updated_at if state is now else state.since)
        ended = T.now() if state is now else T.aware(state.until)
        # It changed, or a merge moved it, and what it was before that was not kept.
        if began > at or (i in moved and ended.date() > moved[i].date()):
            unsure = True
            continue
        if state.status not in ("active", "ended") or oid not in (state.source_id, state.target_id):
            continue
        out.append(SimpleNamespace(id=i, source_id=state.source_id, target_id=state.target_id, evidence=evidence))
    files = {e["file_id"] for x in out for e in x.evidence or [] if e.get("file_id")}
    there = {f for part in _parts(files) for f in conn.execute(sa.select(T.files.c.id).where(
        T.files.c.id.in_(part), T.files.c.deleted_at.is_(None))).scalars()}
    held = []
    for x in out:
        # A version of DataGram from before these states deletes a file without marking it here, so look at the file too.
        kept = [e for e in x.evidence or [] if not e.get("gone") and (not e.get("file_id") or e["file_id"] in there)]
        unsure |= any(e.get("gone") and e["file_id"] in there for e in x.evidence or [])
        if kept or not x.evidence:
            x.evidence = kept
            held.append(x)
    return sorted(held, key=lambda x: x.id), unsure


def _moved_later(conn: Connection, ws: str, oid: str, at: datetime) -> dict[str, datetime]:
    """Links that a later merge, or its undo, moved or hid, with when it first did. A merge does not touch a link's own dates."""
    m = T.merges.c
    out: dict[str, datetime] = {}
    for r in conn.execute(sa.select(m.undo, m.created_at, m.undone_at).where(
            m.workspace_id == ws, sa.or_(m.survivor_id == oid, m.merged_id == oid),
            sa.or_(m.created_at > at, m.undone_at > at))):
        first = min(T.aware(t) for t in (r.created_at, r.undone_at) if t and T.aware(t) > at)
        for x in (*r.undo.get("moved_links", []), *r.undo.get("disabled_links", [])):
            i = x["id"] if isinstance(x, dict) else x
            out[i] = min(first, out.get(i, first))
    return out
