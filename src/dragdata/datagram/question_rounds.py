"""Checked questions asked again on their own: every hour, day or week, or soon after new data. Owners are told when one breaks.

A round asks every question of a workspace, each in a moment of its own, so a slow one holds nothing up. What is kept is
whether each was right and for which wording, never the answer: that is worked out again when an owner looks.
A question that stays wrong is told once. It is told again after it was right in between, or was changed.
"""
from __future__ import annotations

import hashlib
import json
import logging
from datetime import timedelta
from time import monotonic
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import checked as CQ
from . import db as T
from . import notices as NT
from .actions import _Strict
from .ai import OutOfTime
from .config import Settings

log = logging.getLogger("datagram.questions")
R = T.question_rounds
ARRIVAL = "arrival"
EVERY = {"hour": timedelta(hours=1), "day": timedelta(days=1), "week": timedelta(days=7)}
SETTLE = timedelta(minutes=1)  # files often arrive together
LEASE = timedelta(minutes=10)
ONE_SECONDS = 15.0
ROUND_SECONDS = 300.0  # well within the lease. What is left comes first in the next round
NAMED = 3


class Schedule(_Strict):
    every: Literal["hour", "day", "week", "arrival"] | None = None


def _of(row: Any) -> str:
    """Which wording a result belongs to. An owner may have changed the question since."""
    return hashlib.sha256(json.dumps([row.question, row.definition], sort_keys=True).encode()).hexdigest()[:16]


def schedule(conn: Connection, ws: str, every: str | None, user: dict) -> None:
    """The first round starts at once, so that an owner sees that it works."""
    values = {"every": every, "next_at": T.now() if every else None, "lease_until": None, "updated_by": user["email"], "updated_at": T.now()}
    conn.execute(sa.select(T.workspaces.c.id).where(T.workspaces.c.id == ws).with_for_update())  # two owners at the same time
    if not conn.execute(R.update().where(R.c.workspace_id == ws).values(**values)).rowcount:
        conn.execute(R.insert().values(id=T.new_id("qr"), workspace_id=ws, last_at=None, found={}, **values))


def wake(conn: Connection, ws: str) -> None:
    """New data was loaded."""
    conn.execute(R.update().where(R.c.workspace_id == ws, R.c.every == ARRIVAL, R.c.next_at.is_(None)).values(next_at=T.now() + SETTLE))


def overview(conn: Connection, ws: str) -> dict:
    """The questions, each with what the last round said of it, and when they are asked."""
    row = conn.execute(sa.select(R).where(R.c.workspace_id == ws)).first()
    found = row.found if row else {}
    now = {r.id: _of(r) for r in CQ._all(conn, ws)}
    items = [{**x, "last": {"passed": f["passed"], "at": f["at"]} if (f := found.get(x["id"])) and f["of"] == now.get(x["id"]) else None}
             for x in CQ.listed(conn, ws)]
    # Also true for a round that is about to start.
    asking = bool(row and row.every and (row.lease_until or row.next_at and T.aware(row.next_at) <= T.now()))
    return {"items": items, "every": row.every if row else None, "last_at": row.last_at if row else None, "asking": asking}


def _ask(engine: Engine, ws: str, settings: Settings, row: Any) -> bool | None:
    """Whether the answer is right. None when that could not be found out, which is not the same as wrong."""
    try:
        with engine.connect() as conn:
            return CQ.tried(conn, ws, settings, CQ._check(row), monotonic() + ONE_SECONDS)["passed"]
    except OutOfTime:
        return None
    except Exception as exc:  # one that fails must not keep the others from being asked. What it says may hold data
        log.error("checked question %s could not be asked: %s", row.id, type(exc).__name__)
        return None


def ask_one_round(engine: Engine, settings: Settings) -> str | None:
    """Ask the questions of the next workspace that is due. Returns its id, or None when nobody is due."""
    now = T.now()
    # A lease that ran out belongs to a round that never finished, since a finished one takes its lease away.
    due = sa.or_(sa.and_(R.c.next_at <= now, R.c.lease_until.is_(None)), R.c.lease_until < now)
    with engine.begin() as conn:
        mine = conn.execute(sa.select(R).join(T.workspaces, T.workspaces.c.id == R.c.workspace_id).where(
            due, R.c.every.is_not(None), T.workspaces.c.deleted_at.is_(None)).order_by(R.c.next_at).limit(1)).first()
        if mine is None:
            return None
        ws, lease = mine.workspace_id, now + LEASE
        step = EVERY.get(mine.every)
        if not conn.execute(R.update().where(R.c.id == mine.id, due).values(
                lease_until=lease, next_at=now + step if step else None)).rowcount:
            return None
        rows = CQ._all(conn, ws)
    before = mine.found
    # The ones that were asked longest ago come first, so that a round that ends early leaves none out for ever.
    rows.sort(key=lambda r: before.get(r.id, {}).get("at", ""))
    found, new = {r.id: before[r.id] for r in rows if r.id in before}, 0
    until = monotonic() + ROUND_SECONDS
    for r in rows:
        if monotonic() > until:
            break
        of, last = _of(r), before.get(r.id, {})
        told = last.get("of") == of and last["told"]
        passed = _ask(engine, ws, settings, r)
        new += passed is False and not told
        found[r.id] = {"of": of, "passed": passed, "at": T.now().isoformat(), "told": told if passed is None else not passed}
    with engine.begin() as conn:
        # Nothing is said when the schedule was changed meanwhile, or the workspace was deleted.
        if not conn.execute(R.update().where(R.c.id == mine.id, R.c.lease_until == lease).values(
                lease_until=None, last_at=T.now(), found=found)).rowcount:
            return ws
        wrong = [r.question for r in CQ._all(conn, ws) if (f := found.get(r.id)) and f["of"] == _of(r) and f["passed"] is False]
        if new and wrong:
            NT.questions_wrong(conn, ws, wrong[:NAMED], len(wrong))
    return ws
