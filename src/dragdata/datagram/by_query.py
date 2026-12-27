"""A condition that a saved query answers: the objects of a metric or a rule are the ones that the query lists.

It says what no comparison on one object can, such as "customers who bought less than half of what they bought last year".
The query lists objects by their ``_id``. It is always read as a viewer who holds no security label, like a query behind an
action, so a rule finds the same for everyone and never tells anything that is hidden from someone.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import saved_sql as SQ
from . import sql as Q
from .actions import ActionError
from .visibility import EVERYTHING, View

if TYPE_CHECKING:
    from .measures import Condition

SECONDS = 5.0  # each, to read and to run: a page can show many rules
AT_ONCE = 500  # answers that are compared with the ids there are, in one go


def _found(conn: Connection, ws: str, c: Condition, view: View) -> tuple[dict, dict]:
    """The saved query, and the values of all its inputs."""
    try:
        s = SQ.found(conn, ws, view, c.query or "")
    except ActionError as exc:
        raise ActionError("The saved query of a condition is gone, no longer works, or uses something that is hidden from "
                          "some members", 409) from exc
    return s, SQ.values([SQ.Input(**i) for i in s["inputs"]], c.inputs)


def check(conn: Connection, ws: str, c: Condition) -> None:
    """Refuse a condition whose query could never list objects."""
    view = View.load(conn, ws)
    s, _ = _found(conn, ws, c, view)
    with Q.Sandbox(Q.tables(conn, ws, view)) as box:
        if (n := box.width(s["query"])) != 1:
            raise ActionError(f"The saved query {s['name']} gives {n} columns. For a condition it has to give one, the _id of each object")


def ids(conn: Connection, ws: str, c: Condition) -> set[str]:
    """The objects that the query lists now, of whatever type."""
    view = View.load(conn, ws)
    s, given = _found(conn, ws, c, view)
    with Q.Question(conn, ws, s["query"], view, given, SECONDS) as question:
        found = question.answer(rows=Q.MAX_READ, chars=100 * Q.MAX_READ)
    if found["more"]:
        raise ActionError(f"The saved query {s['name']} lists more than {Q.MAX_READ:,} objects")
    if len(found["columns"]) != 1:
        raise ActionError(f"The saved query {s['name']} has to give one column, the _id of each object")
    out = {r[0] for r in found["rows"] if r[0] is not None}
    # A list of names would match nothing, and "not on the list" would then match everything.
    named, o = sorted(v for v in out if isinstance(v, str)), T.objects.c
    if sum(conn.execute(sa.select(sa.func.count()).where(o.workspace_id == ws, o.id.in_(named[i:i + AT_ONCE]))).scalar_one()
           for i in range(0, len(named), AT_ONCE)) < len(out):
        raise ActionError(f"The saved query {s['name']} has to list objects by their _id, such as SELECT _id FROM a table, and it gives something else")
    return out


def behind(conn: Connection, ws: str, c: Condition) -> set[tuple[str, str]]:
    """Every (type, property) whose values can be told from what the query lists."""
    s, _ = _found(conn, ws, c, EVERYTHING)
    with Q.Sandbox(Q.tables(conn, ws, EVERYTHING)) as box:
        return SQ.behind(box, box.reads(s["query"])[0])
