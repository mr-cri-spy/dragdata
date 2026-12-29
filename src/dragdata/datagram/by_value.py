"""Records that are alike, read once with how many there are, so that a metric over a large type does not read every record.

The database puts together the records with the same values of the few properties that a metric uses, and hands over one
row for each combination. What a value means is still decided in Python, by the same code as for a single record, so the
result is the same. It is only worked out once for a thousand invoices with the same status and month.

Amounts are different on nearly every record. So PostgreSQL also adds up, compares and finds the smallest and largest of
those that are written as plain numbers, which it does exactly. Any other value, such as "1,200" or a number with very
many digits, is handed over as it is. SQLite has no exact numbers, so there every different amount is handed over.
"""
from __future__ import annotations

import json
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import narrow
from .conditions import number
from .interfaces import Target
from .row_limits import Rows

OBJ = T.objects.c
_PLAIN = r"^-?[0-9]+(\.[0-9]+)?$"
LONGEST = 14  # Python reads so many digits from JSON without changing one, and keeps all of them when it multiplies two
_COMPARED = {"eq": sa.sql.operators.eq, "ne": sa.sql.operators.ne, "gt": sa.sql.operators.gt, "gte": sa.sql.operators.ge,
             "lt": sa.sql.operators.lt, "lte": sa.sql.operators.le}


@dataclass
class Alike:
    """``n`` records with the same values. ``holds`` has the answer to each comparison that the database made, by its place in
    ``compared``, and ``added`` their total, smallest and largest amount. Both are empty when that is left to Python."""
    n: int
    is_stub: bool
    props: dict[str, Any]
    holds: dict[int, bool] = field(default_factory=dict)
    added: tuple[Decimal, Decimal, Decimal] | None = None


def possible(conn: Connection, t: Target, props: Collection[str]) -> bool:
    """SQLite finds a property by a path, in which these two characters mean something."""
    return conn.dialect.name == "postgresql" or not any(
        c in own for p in props for m in t.maps.values() if (own := p if m is None else m.get(p)) for c in '"\\')


def read(conn: Connection, ws: str, t: Target, props: Collection[str], seen: Rows, worth: Any | None,
         add: Sequence[str] = (), compared: Sequence[tuple[str, str, Any]] = ()) -> Iterator[Alike]:
    """The active records of ``t`` with their values of ``props``.

    ``add`` is the property to add up, or two that are multiplied first, and ``compared`` holds (property, op, value) for
    numbers. A property that is only in these two is left out of ``props`` when its values are plain numbers."""
    postgres = conn.dialect.name == "postgresql"
    tests = [(i, p, op, n) for i, (p, op, v) in enumerate(compared) if op in _COMPARED and (n := number(v)) is not None]
    amounts = list(dict.fromkeys([*add, *(p for _, p, _, _ in tests)])) if postgres else []
    every = list(dict.fromkeys([*props, *add, *(p for p, _, _ in compared)]))
    if not postgres or len(tests) < len(compared):
        amounts, tests = [], []
    for type_id, names in t.maps.items():
        own = {p: name for p in every if (name := p if names is None else names.get(p)) is not None}
        found = sa.select(OBJ.is_stub, OBJ.properties, (sa.cast(OBJ.properties, sa.Text).op("~*")(narrow.CANNOT_OPEN) if postgres else sa.false()).label("shut")).where(
            OBJ.workspace_id == ws, OBJ.object_type_id == type_id, OBJ.status == "active", *([worth] if worth is not None else []),
            *([seen.where()] if seen.limited else []))
        rows = _apart(found, postgres, "o")
        raw = sa.select(rows.c.is_stub, sa.case((rows.c.shut, sa.cast(rows.c.properties, sa.Text))).label("whole"), *(
            sa.case((rows.c.shut, None), else_=sa.cast(rows.c.properties.op("->")(
                sa.literal(name if postgres else f'$."{name}"', sa.String)), sa.Text)).label(f"p{i}") for i, name in enumerate(own.values())))
        r = _apart(raw, postgres, "r")
        col = {p: r.c[f"p{i}"] for i, p in enumerate(own)}
        exact = bool(amounts) and all(p in col for p in amounts)
        by: list[Any] = [r.c.is_stub, r.c.whole]
        sums: list[Any] = []
        if exact:
            text = _apart(sa.select(r, *(sa.func.btrim(col[p], '"').label(f"n{i}") for i, p in enumerate(amounts))), postgres, "n")
            numbers = [text.c[f"n{i}"] for i in range(len(amounts))]
            sure = _apart(sa.select(text, sa.func.coalesce(sa.and_(*(sa.func.length(x) <= LONGEST for x in numbers), *(
                x.op("~")(_PLAIN) for x in numbers)), sa.false()).label("plain")), postgres, "s")
            col, plain, by = {p: sure.c[c.name] for p, c in col.items()}, sure.c.plain, [sure.c.is_stub, sure.c.whole]
            num = {p: sa.cast(sure.c[f"n{i}"], sa.Numeric) for i, p in enumerate(amounts)}
            by += [plain.label("plain"), *(sa.case((plain, _COMPARED[op](num[p], sa.literal(n, sa.Numeric)))).label(f"t{i}") for i, p, op, n in tests)]
            only = [p for p in amounts if p not in props]
            by += [(sa.case((plain, None), else_=c) if p in only else c).label(f"v{i}") for i, (p, c) in enumerate(col.items())]
            if add:
                amount = num[add[0]] * num[add[1]] if len(add) > 1 else num[add[0]]
                sums = [sa.case((plain, amount)).label("amount")]
        else:
            by += [c.label(f"v{i}") for i, c in enumerate(col.values())]
        g = _apart(sa.select(*by, *sums), postgres, "g")
        keys = [c for c in g.c if c.name != "amount"]
        total = [f(g.c.amount) for f in (sa.func.sum, sa.func.min, sa.func.max)] if sums else []
        for row in conn.execute(sa.select(*keys, sa.func.count(), *total).group_by(*keys)):
            m = row._mapping
            if m["whole"] is not None:
                yield Alike(row[len(keys)], row.is_stub, t.read(type_id, json.loads(m["whole"])))
                continue
            values = {p: _value(v) for i, p in enumerate(own) if (v := m[f"v{i}"]) is not None}
            known = exact and m["plain"]
            yield Alike(row[len(keys)], row.is_stub, values, {i: m[f"t{i}"] for i, _, _, _ in tests} if known else {},
                        (row[-3], row[-2], row[-1]) if known and sums else None)


def _apart(q: Any, postgres: bool, name: str) -> Any:
    """PostgreSQL would otherwise put the parts of the query into one, and open the JSON again for each use of a value."""
    return (q.offset(0) if postgres else q).subquery(name)


@lru_cache(maxsize=10_000)
def _value(raw: str) -> Any:
    return json.loads(raw)
