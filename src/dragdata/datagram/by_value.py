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
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import narrow
from .conditions import compare, number
from .interfaces import Target, Way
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
    links: tuple[int, ...] = ()  # how many links each of them has, for each entry of ``counted``
    during: tuple[int, int] = (0, 1)  # the first of several days on which they were there, and the first after that on which they were not
    one: str | None = None  # the id of one of them, where ``follows`` was given


def possible(conn: Connection, t: Target, props: Collection[str]) -> bool:
    postgres = conn.dialect.name == "postgresql"
    return all(narrow.findable(postgres, own) for p in props for m in t.maps.values() if (own := p if m is None else m.get(p)))


def read(conn: Connection, ws: str, t: Target, props: Collection[str], seen: Rows, worth: Any | None,
         add: Sequence[str] = (), compared: Sequence[tuple[str, str, Any]] = (), counted: Sequence[Mapping[str, Way | None]] = (),
         follows: Sequence[tuple[str, str]] = (), there: tuple[Sequence[Any], Any, Any] | None = None) -> Iterator[Alike]:
    """The active records of ``t`` with their values of ``props``.

    ``add`` is the property to add up, or two that are multiplied first, and ``compared`` holds (property, op, value) for
    numbers. A property that is only in these two is left out of ``props`` when its values are plain numbers. ``counted`` holds,
    for each kind of link to count, what it is on each object type: records with as many links are alike. ``follows`` holds
    (link type, the end that these records are at): records are then alike only if they are linked to the very same ones. ``there`` replaces "active" by conditions of its own,
    with the two numbers for ``during``."""
    postgres = conn.dialect.name == "postgresql"
    tests = [(i, p, op, n) for i, (p, op, v) in enumerate(compared) if op in _COMPARED and (n := number(v)) is not None]
    amounts = list(dict.fromkeys([*add, *(p for _, p, _, _ in tests)])) if postgres else []
    every = list(dict.fromkeys([*props, *add, *(p for p, _, _ in compared)]))
    if not postgres or len(tests) < len(compared):
        amounts, tests = [], []
    for type_id, names in t.maps.items():
        own = {p: name for p in every if (name := p if names is None else names.get(p)) is not None}
        links = [_links(ws, w, i) if (w := each.get(type_id)) else None for i, each in enumerate(counted)]
        many = [f"l{i}" for i in range(len(links))]
        same = [_same(ws, link, own, i) for i, (link, own) in enumerate(follows)]
        whom = [f"w{i}" for i in range(len(same))]
        apart = [*many, *whom, *(["id"] if same else []), *(["since", "until"] if there else [])]
        found = sa.select(OBJ.is_stub, OBJ.properties, *([there[1].label("since"), there[2].label("until")] if there else []), *([OBJ.id] if same else []), *(sa.func.coalesce(x.c.ids, "").label(n) for n, x in zip(whom, same)), *(sa.func.coalesce(x.c.n, 0).label(n) if x is not None else sa.literal_column("0").label(n) for n, x in zip(many, links)), (sa.cast(OBJ.properties, sa.Text).bool_op("~*")(narrow.CANNOT_OPEN) if postgres else sa.false()).label("shut")).where(
            OBJ.workspace_id == ws, OBJ.object_type_id == type_id, *(there[0] if there else [OBJ.status == "active"]), *([worth] if worth is not None else []),
            *([seen.where()] if seen.limited else []))
        for x in [*links, *same]:
            if x is not None:
                found = found.outerjoin(x, x.c.id == OBJ.id)
        rows = _apart(found, postgres, "o")
        raw = sa.select(rows.c.is_stub, *(rows.c[n] for n in apart), sa.case((rows.c.shut, sa.cast(rows.c.properties, sa.Text))).label("whole"), *(
            sa.case((rows.c.shut, None), else_=sa.cast(rows.c.properties.op("->")(
                sa.literal(name if postgres else f'$."{name}"', sa.String)), sa.Text)).label(f"p{i}") for i, name in enumerate(own.values())))
        r = _apart(raw, postgres, "r")
        col = {p: r.c[f"p{i}"] for i, p in enumerate(own)}
        exact = bool(amounts) and all(p in col for p in amounts)
        by: list[Any] = [r.c.is_stub, r.c.whole, *(r.c[n] for n in apart)]
        sums: list[Any] = []
        if exact:
            text = _apart(sa.select(r, *(sa.func.btrim(col[p], '"').label(f"n{i}") for i, p in enumerate(amounts))), postgres, "n")
            numbers = [text.c[f"n{i}"] for i in range(len(amounts))]
            sure = _apart(sa.select(text, sa.func.coalesce(sa.and_(*(sa.func.length(x) <= LONGEST for x in numbers), *(
                x.bool_op("~")(_PLAIN) for x in numbers)), sa.false()).label("plain")), postgres, "s")
            col, plain, by = {p: sure.c[c.name] for p, c in col.items()}, sure.c.plain, [sure.c.is_stub, sure.c.whole, *(sure.c[n] for n in apart)]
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
        keys = [c for c in g.c if c.name not in ("amount", "id", *whom)]
        total = [f(g.c.amount) for f in (sa.func.sum, sa.func.min, sa.func.max)] if sums else []
        one = [sa.func.min(g.c.id).label("one")] if same else []
        for row in conn.execute(sa.select(*keys, sa.func.count(), *one, *total).group_by(*keys, *(g.c[n] for n in whom))):
            m = row._mapping
            first = m["one"] if same else None
            linked = tuple(int(m[n]) for n in many)
            during = (m["since"], m["until"]) if there else (0, 1)
            if m["whole"] is not None:
                yield Alike(row[len(keys)], row.is_stub, t.read(type_id, json.loads(m["whole"])), links=linked, during=during, one=first)
                continue
            values = {p: _value(v) for i, p in enumerate(own) if (v := m[f"v{i}"]) is not None}
            known = exact and m["plain"]
            yield Alike(row[len(keys)], row.is_stub, values, {i: m[f"t{i}"] for i, _, _, _ in tests} if known else {},
                        (row[-3], row[-2], row[-1]) if known and sums else None, linked, during, first)


def _links(ws: str, w: Way, i: int) -> Any:
    """How many links of one kind each record has that has any."""
    k = T.links.c
    ends = [sa.select(end.label("id")).where(k.workspace_id == ws, k.link_type_id == w.link_type_id, k.status == "active")
            for way, end in (("out", k.source_id), ("in", k.target_id)) if w.direction in (None, way)]
    each = (sa.union_all(*ends) if len(ends) > 1 else ends[0]).subquery(f"e{i}")
    return sa.select(each.c.id, sa.func.count().label("n")).group_by(each.c.id).subquery(f"d{i}")


def _same(ws: str, link_type_id: str, own: str, i: int) -> Any:
    """The records that each record is linked to, as one text. In another order it would only put fewer records together."""
    k = T.links.c
    here, there = (k.source_id, k.target_id) if own == "source" else (k.target_id, k.source_id)
    each = sa.select(here.label("id"), there.label("other")).where(k.workspace_id == ws, k.link_type_id == link_type_id, k.status == "active").order_by(here, there).subquery(f"f{i}")
    return sa.select(each.c.id, sa.func.aggregate_strings(each.c.other, ",").label("ids")).group_by(each.c.id).subquery(f"s{i}")


def reached(conn: Connection, ws: str, link_type_id: str, own: str, type_id: str, props: Collection[str]) -> Iterator[tuple[str, int, tuple, dict | None]] | None:
    """For each record at the ``own`` end of a kind of link: how many of the active records at the other end have the same values
    of ``props``, what these are as one key, and as values. None instead of the values of records that are only referred to.
    The result as a whole is None if the database cannot look for one of these names."""
    postgres = conn.dialect.name == "postgresql"
    names = sorted(props)
    if not all(narrow.findable(postgres, p) for p in names):
        return None
    k = T.links.c
    here, there = (k.source_id, k.target_id) if own == "source" else (k.target_id, k.source_id)
    whole = sa.cast(OBJ.properties, sa.Text)
    rows = _apart(sa.select(here.label("owner"), OBJ.is_stub, OBJ.properties, (whole.bool_op("~*")(narrow.CANNOT_OPEN) if postgres else sa.false()).label("shut")).join(
        T.links, there == OBJ.id).where(k.workspace_id == ws, k.link_type_id == link_type_id, k.status == "active", OBJ.workspace_id == ws,
                                        OBJ.object_type_id == type_id, OBJ.status == "active"), postgres, "o")
    shut = sa.or_(rows.c.shut, rows.c.is_stub)
    one = _apart(sa.select(rows.c.owner, rows.c.is_stub, sa.case((sa.and_(rows.c.shut, sa.not_(rows.c.is_stub)), sa.cast(rows.c.properties, sa.Text))).label("whole"), *(
        sa.case((shut, None), else_=sa.cast(rows.c.properties.op("->")(sa.literal(p if postgres else f'$."{p}"', sa.String)), sa.Text)).label(f"p{i}")
        for i, p in enumerate(names))), postgres, "r")

    def found() -> Iterator[tuple[str, int, tuple, dict | None]]:
        known: dict[tuple, dict | None] = {}
        for owner, *key, n in conn.execute(sa.select(*one.c, sa.func.count()).group_by(*one.c)):
            raw = tuple(key)
            if raw not in known:
                stub, text, *each = raw
                known[raw] = None if stub else json.loads(text) if text is not None else {p: _value(v) for p, v in zip(names, each) if v is not None}
            yield owner, n, raw, known[raw]
    return found()


Spread = Callable[..., dict[str, list[tuple[Any, int]]]]


def spread(conn: Connection, t: Target, here: Sequence[Any], props: Collection[str], parts: sa.Table | None = None) -> Spread:
    """Each different value of these properties of the records in ``here``, and how many have it. One look at each record is
    enough for all of its properties. ``parts`` has the ``id`` and the ``part`` of each record, and what comes back then tells
    it for the parts that it is asked about, such as ``of(1, 3)``. For PostgreSQL only."""
    out: dict[str, dict[int, Counter]] = {}
    whole = sa.cast(OBJ.properties, sa.Text)
    shut = whole.bool_op("~*")(narrow.CANNOT_OPEN)
    part = parts.c.part if parts is not None else sa.literal_column("0")
    among: Any = T.objects if parts is None else T.objects.join(parts, parts.c.id == OBJ.id)
    for type_id, names in t.maps.items():
        called: dict[str, list[str]] = {}
        for p in props:
            if (own := p if names is None else names.get(p)) is not None:
                called.setdefault(own, []).append(p)
        mine = [*here, OBJ.object_type_id == type_id]
        o = _apart(sa.select(OBJ.properties, part.label("part"), shut.label("shut")).select_from(among).where(*mine), True, "o")
        pair = sa.func.json_each(sa.case((o.c.shut, sa.literal("{}", sa.Text).cast(sa.JSON)), else_=o.c.properties)).table_valued("key", "value").render_derived(name="pair")
        one = _apart(sa.select(o.c.part, pair.c.key, sa.cast(pair.c.value, sa.Text).label("raw")).select_from(o.join(pair, sa.true())).where(pair.c.key.in_([*called])), True, "one")
        found = [*conn.execute(sa.select(one.c.part, one.c.key, one.c.raw, sa.func.count()).group_by(one.c.part, one.c.key, one.c.raw)),
                 *((w, k, json.dumps(v), 1) for w, text in conn.execute(sa.select(part, whole).select_from(among).where(*mine, shut)) for k, v in json.loads(text).items())]
        for w, key, raw, n in found:
            for p in called.get(key, ()):
                out.setdefault(p, {}).setdefault(w, Counter())[raw] += n

    def of(*which: int) -> dict[str, list[tuple[Any, int]]]:
        return {p: [(json.loads(raw), n) for raw, n in sum((c for w, c in each.items() if w in which), Counter()).items()] for p, each in out.items()}
    return of


def in_order(conn: Connection, t: Target, prop: str, here: Sequence[Any], order: Sequence[Any], key: Callable[[Any], tuple],
             descending: bool, start: int, size: int) -> list[str]:
    """The ids of one page of the records in ``here``, sorted by a property and, where that is the same, by ``order``. Those
    without a value come last either way. The different values are put in order in Python, and then only the records with the
    few values of this page are looked for. For PostgreSQL only."""
    whole = sa.cast(OBJ.properties, sa.Text)
    shut = whole.bool_op("~*")(narrow.CANNOT_OPEN)
    kinds = [(OBJ.object_type_id == type_id, sa.cast(OBJ.properties.op("->")(sa.literal(own, sa.String)), sa.Text))
             for type_id, names in t.maps.items() if (own := prop if names is None else names.get(prop)) is not None]
    raw = sa.case((shut, None), *kinds, else_=None)
    # A record that the database cannot open stands for itself.
    one = _apart(sa.select(raw.label("raw"), sa.case((shut, OBJ.id)).label("alone")).where(*here), True, "one")
    alone = {i: t.read(kind, json.loads(text)).get(prop) for i, kind, text in conn.execute(sa.select(OBJ.id, OBJ.object_type_id, whole).where(*here, shut))}
    blocks: dict[tuple, tuple[list[str | None], list[str], int]] = {}
    for r, i, n in conn.execute(sa.select(one.c.raw, one.c.alone, sa.func.count()).group_by(one.c.raw, one.c.alone)):
        k = key(alone[i] if i else None if r is None else _value(r))
        raws, ids, so_far = blocks.get(k, ([], [], 0))
        if i:
            ids.append(i)
        else:
            raws.append(r)
        blocks[k] = (raws, ids, so_far + n)

    def records(some: list[tuple]) -> Any:
        raws, ids = [r for k in some for r in blocks[k][0]], [i for k in some for i in blocks[k][1]]
        return sa.or_(sa.and_(sa.not_(shut), sa.or_(raw.in_([r for r in raws if r is not None]), *([raw.is_(None)] if None in raws else []))), OBJ.id.in_(ids))
    out: list[str] = []
    between: list[tuple] = []  # they fit on the page whole, so they are looked for together
    at, stop = 0, start + size
    parts: list[tuple[list[tuple], int, int]] = []
    for k in [*sorted((k for k in blocks if k), reverse=descending), *(k for k in blocks if not k)]:
        n = blocks[k][2]
        if start <= at and at + n <= stop:
            between.append(k)
        elif at < stop and at + n > start:
            if between:
                parts.append((between, 0, size))
                between = []
            parts.append(([k], max(0, start - at), min(stop, at + n) - max(start, at)))
        at += n
    if between:
        parts.append((between, 0, size))
    for some, skip, many in parts:
        found = conn.execute(sa.select(OBJ.id, raw).where(*here, records(some)).order_by(*order).offset(skip).limit(many)).all()
        place = {k: n for n, k in enumerate(some)}
        out += [i for i, _ in sorted(found, key=lambda x: place[key(alone[x[0]] if x[0] in alone else None if x[1] is None else _value(x[1]))])] if len(some) > 1 else [i for i, _ in found]
    return out


FEW = 2_000  # different values of one property that a condition is worked out for


def passing(conn: Connection, t: Target, here: Sequence[Any], tests: Mapping[str, Sequence[tuple[str, Any]]]) -> Any | None:
    """The records in ``here`` whose properties pass, as a condition for the database: each different value of a property is
    checked once, in Python, and plain numbers are compared with a number by the database. ``tests`` holds (op, value). None if there are too many, or if the database cannot open a record. For PostgreSQL only."""
    if conn.execute(sa.select(OBJ.id).where(*here, sa.cast(OBJ.properties, sa.Text).bool_op("~*")(narrow.CANNOT_OPEN)).limit(1)).first():
        return None
    kinds = []
    for type_id, names in t.maps.items():
        these = [OBJ.object_type_id == type_id]
        for p, asked in tests.items():
            own = p if names is None else names.get(p)
            raw = sa.cast(OBJ.properties.op("->")(sa.literal(own, sa.String)), sa.Text) if own is not None else sa.null()
            limits = [(op, n) for op, v in asked if op in _COMPARED and (n := number(v)) is not None]
            text = sa.func.btrim(raw, '"')
            plain = sa.func.coalesce(sa.and_(sa.func.length(text) <= LONGEST, text.bool_op("~")(_PLAIN)), sa.false()) if own is not None and len(limits) == len(asked) else None
            one = _apart(sa.select(raw.label("raw")).where(*here, *these[:1], OBJ.is_stub.is_(False), *([sa.not_(plain)] if plain is not None else [])), True, "one")
            found = conn.execute(sa.select(one.c.raw).distinct().limit(FEW + 1)).scalars().all()
            if len(found) > FEW:
                return None
            good = [v for v in found if _meets(None if v is None else _value(v), asked)]
            passes = sa.or_(raw.in_([v for v in good if v is not None]), *([raw.is_(None)] if None in good else []))
            if plain is not None:
                passes = sa.case((plain, sa.and_(*(_COMPARED[op](sa.cast(text, sa.Numeric), sa.literal(n, sa.Numeric)) for op, n in limits))), else_=passes)
            these.append(passes)
        kinds.append(sa.and_(*these))
    return sa.or_(OBJ.is_stub, *kinds)


def _meets(value: Any, tests: Sequence[tuple[str, Any]]) -> bool:
    return all(compare(value, op, right) for op, right in tests)


def _apart(q: Any, postgres: bool, name: str) -> Any:
    """PostgreSQL would otherwise put the parts of the query into one, and open the JSON again for each use of a value."""
    return (q.offset(0) if postgres else q).subquery(name)


@lru_cache(maxsize=10_000)
def _value(raw: str) -> Any:
    return json.loads(raw)
