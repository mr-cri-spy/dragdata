"""Lists that say how things stood on one day, such as "Stock as on 31-Oct-2026" or the dues of every customer.

November's list does not disagree with October's: it takes its place. What was true on the day of a list stays true until
the day before the next list of the same kind. So a customer who has paid and is not in the new list owes nothing today, and
the earlier day can still be asked for. It does not matter which of the lists is loaded first.

Two lists are of the same kind if the lines above them, the names of their files and sheets and their columns are the same
but for dates and numbers. Where that is not so, such as the stock of another godown, neither ends the other.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import date, timedelta

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import valid_time as V
from .extract import Table

D, P, R = T.day_sheets.c, T.value_periods.c, T.records.c


def starts(table: Table) -> str | None:
    """The first day on which the list counts. Evening in India can be a day ahead of the server, and such a list counts at
    once. One of a later day is a plan, and is read like any other."""
    if not table.as_on:
        return None
    today = V.today()
    return None if table.as_on > (date.fromisoformat(today) + timedelta(days=1)).isoformat() else min(table.as_on, today)


def note(conn: Connection, ws: str, dataset_id: str, file_id: str, table: Table, day: str) -> None:
    conn.execute(T.day_sheets.insert().values(dataset_id=dataset_id, workspace_id=ws, file_id=file_id, day=day, series=table.series, until=None))


def _in_use(ws: str) -> tuple:
    f = T.files.c
    return f.id == D.file_id, D.workspace_id == ws, f.deleted_at.is_(None), f.status != "SUPERSEDED"


def other_members(conn: Connection, ws: str, dataset_id: str) -> int:
    """How many records are in only one of two lists of the same kind for the same day. Both lists count, and where they give one record two
    values, that is a question for a person. But nobody would be asked about a customer whom only one of them names."""
    mine = conn.execute(sa.select(D.series, D.day).where(D.dataset_id == dataset_id)).first()
    if mine is None:
        return 0
    others = sa.select(D.dataset_id).join(T.files, T.files.c.id == D.file_id).where(
        *_in_use(ws), D.series == mine.series, D.day == mine.day, D.dataset_id != dataset_id)
    if conn.execute(others.limit(1)).first() is None:
        return 0
    def of(which: sa.ColumnElement[bool]) -> set[str]:
        return set(conn.execute(sa.select(R.object_id).distinct().where(which, R.object_id.is_not(None))).scalars())
    return len(of(R.dataset_id == dataset_id) ^ of(R.dataset_id.in_(others)))


def forget(conn: Connection, file_id: str) -> None:
    conn.execute(T.day_sheets.delete().where(D.file_id == file_id))


def settle(conn: Connection, ws: str) -> set[str]:
    """Each list ends the day before the next of its kind. Returns the objects for which something else is true now."""
    sheets: dict[str, list] = defaultdict(list)
    for s in conn.execute(sa.select(T.day_sheets).join(T.files, T.files.c.id == D.file_id).where(*_in_use(ws))):
        sheets[s.series].append(s)
    touched: set[str] = set()
    now = V.today()
    for of_kind in sheets.values():
        for s in of_kind:
            later = min((x.day for x in of_kind if x.day > s.day), default=None)
            until = (date.fromisoformat(later) - timedelta(days=1)).isoformat() if later else None
            if until == s.until:
                continue
            conn.execute(T.day_sheets.update().where(D.dataset_id == s.dataset_id).values(until=until))
            mine = P.record_id.in_(sa.select(R.id).where(R.dataset_id == s.dataset_id))
            touched.update(conn.execute(sa.select(P.object_id).where(mine)).scalars())
            conn.execute(T.value_periods.update().where(mine).values(valid_to=until, due=V.next_change(s.day, until, now)))
    return touched


def only_rows(conn: Connection, ids: Iterable[str]) -> set[str]:
    """Those that are nothing but a row of a list, known by what it says. When the list is over, so are they."""
    listed, o = sorted(ids), T.objects.c
    return {x for i in range(0, len(listed), 500) for x in conn.execute(sa.select(o.id).where(
        o.id.in_(listed[i:i + 500]), o.key_value.like("row:%"))).scalars()}
