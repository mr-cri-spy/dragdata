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


def note(conn: Connection, ws: str, dataset_id: str, file_id: str, type_id: str, table: Table, day: str) -> None:
    conn.execute(T.day_sheets.insert().values(dataset_id=dataset_id, workspace_id=ws, file_id=file_id, day=day,
                                              series=f"{type_id}:{table.series}", until=None))


def forget(conn: Connection, file_id: str) -> None:
    conn.execute(T.day_sheets.delete().where(D.file_id == file_id))


def settle(conn: Connection, ws: str) -> set[str]:
    """Each list ends the day before the next of its kind. Returns the objects for which something else is true now."""
    f = T.files.c
    sheets: dict[str, list] = defaultdict(list)
    for s in conn.execute(sa.select(T.day_sheets).join(T.files, f.id == D.file_id).where(
            D.workspace_id == ws, f.deleted_at.is_(None), f.status != "SUPERSEDED")):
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
