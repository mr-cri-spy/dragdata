"""A long list for a program, read page by page and still as it was at one moment.

Usually each page is read when it is asked for, so a record that changes between two pages can be missing or come twice in a sort
order, and a total made from the pages fits no moment. With ``fixed`` the first question reads the whole list at once, in one look
at the database, and keeps its pages for a few minutes. The others are handed out from there, which also saves sorting it again.

* **Only who asked gets the pages**, with the same question. What they may see is worked out again for each page, and if it is not
  what it was, or a type changed, the rest is refused.
* **They are copies of values**, so they are deleted after ``MINUTES``, whether somebody still reads them or not.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from collections import Counter
from datetime import timedelta
from itertools import islice
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import db as T
from . import explore as E
from . import measures as M
from .actions import ActionError
from .agent_access import Chosen
from .pipeline import jsonable
from .programs import Page, columns_for, in_order, onward, record
from .row_limits import Rows
from .visibility import View

MOST = 100_000  # records in one list
MINUTES = 10
LISTS = 10  # of one reader. The oldest makes room for a new one
START = "fx_"
L, P = T.fixed_lists, T.fixed_pages


def _digest(*said: Any) -> str:
    return hashlib.sha256(json.dumps(jsonable(said), sort_keys=True).encode()).hexdigest()


def _asked(q: Page) -> str:
    return _digest(q.model_dump(mode="json", exclude={"after", "size", "fixed"}))


def _open(view: View, rows: Rows, only: Chosen | None, columns: dict, hidden: list[str]) -> str:
    """All that decides what this reader gets to see."""
    return _digest({t: sorted(p) for t, p in view.hidden.items()}, sorted(view.files), sorted(view.closed), rows.sees, rows.limited, only and only.model_dump(), columns, hidden)


def begin(engine: Engine, conn: Connection, ws: str, q: Page, who: str, view: View, rows: Rows, only: Chosen | None, tell_hidden: bool) -> dict:
    """The first page. ``conn`` sees one moment, and what is kept is written on a connection of its own."""
    d, about, columns, hidden = columns_for(conn, ws, q, view, rows, tell_hidden)
    among = onward(conn, ws, q, view, rows)
    at = T.now()
    found = [*islice(M._matching(conn, ws, d, about, Counter(), also=[*columns, *([q.sort] if q.sort else [])], seen=rows,
                                 of=None if among is None else E._Given(among)), MOST + 1)]
    if len(found) > MOST:
        raise ActionError(f"These are more than {MOST:,} records, too many to keep as they are now. Narrow them down, or read them without 'fixed'", 422)
    found = in_order(found, q)
    lid, pages = T.new_id(START.rstrip("_")), max(1, -(-len(found) // q.size))

    def one(n: int) -> dict:
        part = found[n * q.size:(n + 1) * q.size]
        return jsonable({"objects": [record(o, v, columns) for o, v in part], "next": f"{lid}.{n + 1}" if n + 1 < pages else None, "as_of": at,
                         **({"hidden": hidden} if tell_hidden else {})})
    if pages > 1:
        with engine.begin() as keep:
            forget(keep)
            older = keep.execute(sa.select(L.c.id).where(L.c.asked_by == who).order_by(L.c.created_at.desc(), L.c.id).offset(LISTS - 1)).scalars().all()
            keep.execute(L.delete().where(L.c.id.in_(older)))
            keep.execute(L.insert().values(id=lid, workspace_id=ws, asked_by=who, asked=_asked(q), may_see=_open(view, rows, only, columns, hidden), created_at=at))
            for n in range(1, pages):  # one after the other, so that the whole list is never in memory as text
                keep.execute(P.insert().values(list_id=lid, number=n, body=gzip.compress(json.dumps(one(n)).encode(), 6)))
    return one(0)


def go_on(conn: Connection, ws: str, q: Page, who: str, view: View, rows: Rows, only: Chosen | None, tell_hidden: bool) -> dict:
    """A later page. ``size`` is what it was for the first one."""
    lid, _, number = (q.after or "").partition(".")
    kept = conn.execute(sa.select(L).where(L.c.id == lid, L.c.workspace_id == ws, L.c.asked_by == who, L.c.created_at > _oldest())).mappings().first()
    body = conn.execute(sa.select(P.c.body).where(P.c.list_id == lid, P.c.number == int(number))).scalar() if kept and number.isascii() and number.isdigit() and len(number) < 7 else None
    if kept is None or body is None:
        raise ActionError(f"This list is not kept any more. It is there for {MINUTES} minutes. Start again with the first page", 410)
    if kept["asked"] != _asked(q):
        raise ActionError("Ask for the next page with the same question as for the first one", 422)
    _, _, columns, hidden = columns_for(conn, ws, q, view, rows, tell_hidden)
    if kept["may_see"] != _open(view, rows, only, columns, hidden):
        raise ActionError("What you may see here changed since the first page. Start again", 409)
    out: dict = json.loads(gzip.decompress(body))
    return out


def _oldest() -> Any:
    return T.now() - timedelta(minutes=MINUTES)


def forget(conn: Connection) -> None:
    conn.execute(L.delete().where(L.c.created_at <= _oldest()))


def clear_away(engine: Engine) -> None:
    """For the worker, so that nothing stays when nobody asks again."""
    with engine.begin() as conn:
        forget(conn)
