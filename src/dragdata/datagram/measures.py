"""Metrics and rules a workspace defines as data, evaluated over the graph.

A **metric** is a number: a count, sum, average, minimum, maximum or distinct count of one object
type, or the value at one place among them such as the median, optionally filtered and grouped. A **rule** lists the objects that need attention because all
of its conditions hold. Both report exactly which objects they used and how many they left out, so
a number can be traced to its objects, and from there to its source rows. Definitions are data, and no
model is called. A property can be a formula, which ``formulas`` works out.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Callable, Collection, Container, Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Context, Decimal, localcontext
from functools import partial
from itertools import chain, islice, pairwise
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_serializer, model_validator
from sqlalchemy.engine import Connection

from . import areas
from . import by_value
from . import code_functions as CF
from . import db as T
from . import formats
from . import formulas as F
from . import graphops as G
from . import interfaces as I
from . import linked as L
from . import lists
from . import narrow
from . import series
from . import splits
from .actions import ActionError, Name, PropName, Scalar, _number, _plain, _rounded, _Strict, compare
from .conditions import WIDE, typed
from .past import Past, State, TooMuchHistory, can_be_quick, end_of
from .pipeline import _record_ontology_change
from .row_limits import Rows
from .visibility import EVERYTHING, View

EVERY_ROW = Rows()
CURRENCY = re.compile(r"currency(_?code)?", re.I)
OF_AMOUNTS = ("sum", "avg", "min", "max", "percentile")  # the results that mixed currencies spoil
OF_DATES = ("avg", "min", "max", "percentile")  # what can be asked of dates too
DATED = ("date", "datetime")
MICRO = timedelta(microseconds=1)
MAX_GROUPS = 50
MAX_COLUMNS = 12  # of the second split
MANY = 2_000  # objects to follow links from
MAX_POINTS = 31
MAX_PARTS = 10  # other metrics that one is worked out from, however deep
DOES = {"plus": "add", "minus": "take away", "over": "divide by"}
PART = ("value", "objects_used", "left_out", "warning")  # what is shown of each part
ONLY_TODAY = "a saved query or a function answers only for today"
MAX_READS = 300_000  # objects read for one trend, about two seconds; a bigger type gets fewer points


class Condition(_Strict):
    """``property <op> value``, a comparison on how many links of one type the object has, or whether a saved query or a function lists it."""
    property: PropName | None = None
    part: PropName | None = None  # a field, where the property holds groups of them. Conditions on the same property are then about one group
    link_type_id: str | None = Field(default=None, max_length=40)
    query: str | None = Field(default=None, min_length=1, max_length=40)  # the id of a saved query that lists objects by their ``_id``
    function: str | None = Field(default=None, min_length=1, max_length=80)  # a function in code that gives a list of records
    inputs: dict[str, Scalar] = Field(default_factory=dict, max_length=10)  # values for either, for a query instead of its own first ones
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "is_set", "is_empty", "near", "inside", "touches", "like", "not_like"]
    value: Scalar | list[Scalar] | None = None
    days_from_today: int | None = Field(default=None, ge=-36500, le=36500)

    @model_validator(mode="after")
    def _shape(self) -> Condition:
        if [self.property, self.link_type_id, self.query, self.function].count(None) != 3:
            raise ValueError("a condition reads exactly one property, one link type, one saved query or one function")
        if self.part and not self.property:
            raise ValueError("only a property has parts")
        if self.by_list():
            if self.op not in ("in", "not_in") or self.value is not None or self.days_from_today is not None:
                raise ValueError("a saved query or a function takes in or not_in, without a value")
            return self
        if self.inputs:
            raise ValueError("only a saved query or a function has inputs")
        if self.op in ("is_set", "is_empty"):
            if self.value is not None or self.days_from_today is not None:
                raise ValueError(f"{self.op} takes no value")
            return self
        if (self.value is None) == (self.days_from_today is None):
            raise ValueError(f"{self.op} needs either value or days_from_today")
        if (self.op in ("in", "not_in")) != isinstance(self.value, list):
            raise ValueError("in and not_in take a list, other comparisons take one value")
        if self.op in ("near", "inside", "touches") and (self.link_type_id or self.days_from_today is not None):
            raise ValueError("only a property can be a place")
        if self.op in ("like", "not_like") and (self.link_type_id or self.days_from_today is not None):
            raise ValueError("only a property can look like something")
        typed(self.op, self.value)
        return self

    @model_serializer(mode="wrap")
    def _said(self, plain: Any) -> dict:
        """Without what is not used, so that an older version can still read a saved one."""
        return {k: v for k, v in plain(self).items() if v or k not in ("part", "query", "function", "inputs")}

    def by_list(self) -> bool:
        """Whether something else lists the objects that it is true for, as they are today."""
        return bool(self.query or self.function)


class MeasureDefinition(_Strict):
    kind: Literal["metric", "rule"]
    name: Name
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=1000)
    object_type_id: str = Field(max_length=40)
    conditions: list[Condition] = Field(default_factory=list, max_length=20)
    aggregate: Literal["count", "sum", "avg", "min", "max", "count_distinct", "percentile"] = "count"
    percentile: int | None = Field(default=None, ge=1, le=99)  # so many of a hundred values are at or below the result: 50 is the median
    property: PropName | None = None
    times: PropName | None = None  # each value is first multiplied by this property of the same object
    group_by: PropName | None = None
    group_every: splits.Every | None = None  # a date is split into days, weeks and so on
    year_starts: int | None = Field(default=None, ge=1, le=12)  # the month in which a year starts, for quarters and years
    group_bands: list[Annotated[int | float, Field(allow_inf_nan=False)]] = Field(default_factory=list, max_length=splits.MAX_BANDS)  # a number is split into bands that start at these
    group_width: Annotated[int | float, Field(gt=0, allow_inf_nan=False)] | None = None  # or into steps of this width
    then_by: PropName | None = None  # each group is split again by this one
    plus: list[Name] = Field(default_factory=list, max_length=5)  # other saved metrics to add
    minus: list[Name] = Field(default_factory=list, max_length=5)  # and to take away
    over: Name | None = None  # then divide by another one
    percent: bool = False
    severity: Literal["low", "medium", "high"] = "medium"

    @model_validator(mode="after")
    def _shape(self) -> MeasureDefinition:
        if self.kind == "rule":
            if not self.conditions:
                raise ValueError("a rule needs at least one condition")
            if self.aggregate != "count" or self.property or self.times or self.group_by or self.uses():
                raise ValueError("a rule lists objects; use a metric to add numbers up, group or combine them")
        elif (self.aggregate == "count") != (self.property is None):
            raise ValueError("count takes no property, and every other calculation needs one")
        elif self.times and self.aggregate == "count_distinct":
            raise ValueError("only numbers can be multiplied, not a count of different values")
        if (self.aggregate == "percentile") != (self.percentile is not None):
            raise ValueError("a percentile needs its place from 1 to 99, such as 50 for the median, and nothing else has one")
        if self.group_width and self.group_width < splits.NARROWEST:
            raise ValueError("The steps are too narrow to tell one from the next")
        if (self.group_every or self.group_bands or self.group_width or self.then_by) and not self.group_by:
            raise ValueError("choose first what to split by")
        if self.then_by and self.then_by == self.group_by:
            raise ValueError("choose another property for the second split")
        if self.year_starts and self.group_every not in ("quarter", "year"):
            raise ValueError("only quarters and years depend on the month in which a year starts")
        if [bool(self.group_every), bool(self.group_bands), bool(self.group_width)].count(True) > 1:
            raise ValueError("a split is by dates, by bands of a number or by steps of one width, and not by two of them")
        if any(b <= a for a, b in pairwise(Decimal(str(x)) for x in self.group_bands)):  # as they are compared with the values
            raise ValueError("each band has to start at a higher number than the one before it")
        if self.name in (name for _, name in self.uses()):
            raise ValueError("a metric cannot use itself")
        if self.times and self.property is None:
            raise ValueError("choose the property to multiply")
        if len({*self.plus, *self.minus}) < len(self.plus) + len(self.minus):
            raise ValueError("each metric can be added or taken away once")
        if self.percent and not self.over:
            raise ValueError("only a metric that is divided by another can be a percentage")
        return self

    def properties(self) -> list[str]:
        """Every property it reads."""
        return [p for p in (self.property, self.times, self.group_by, self.then_by, *(c.property for c in self.conditions)) if p]

    def split(self) -> dict[str, Any]:
        """How it is split, for the metrics that it is worked out from."""
        return {"group_by": self.group_by, "group_every": self.group_every, "year_starts": self.year_starts,
                "group_bands": self.group_bands, "group_width": self.group_width, "then_by": self.then_by}

    def uses(self) -> list[tuple[str, str]]:
        """The other metrics it is worked out from, each with what is done with it."""
        return [*(("plus", n) for n in self.plus), *(("minus", n) for n in self.minus), *([("over", self.over)] if self.over else [])]


def _check_references(conn: Connection, ws: str, d: MeasureDefinition, view: View) -> I.Target:
    t = F.target(conn, ws, d.object_type_id)
    if t is None:
        raise ActionError("Object type not found", 404)
    if t.problem:
        raise ActionError(f"The {t.name} interface needs attention: {t.problem}")
    known = {p["name"] for p in t.properties}
    for p in d.properties():
        if t.calculated and (problem := t.calculated.problems.get(p)):
            raise ActionError(f"The formula {p} needs attention: {problem}")
        if p not in known:
            raise ActionError(f"{p!r} is not a property of {t.name}")
        if t.hides(view, p):
            raise ActionError(f"It uses {p}, which is hidden from your role", 403)
    split = next((lists.element(p.get("type")) or p.get("type") for p in t.properties if p["name"] == d.group_by), None)
    if d.group_every and split not in DATED:
        raise ActionError(f"{d.group_by} of {t.name} is not a date, so it cannot be split by {d.group_every}")
    if d.group_every == "hour" and split != "datetime":
        raise ActionError(f"{d.group_by} of {t.name} has no time of day, so it cannot be split by hour")
    if (d.group_bands or d.group_width) and split not in ("integer", "decimal"):
        raise ActionError(f"{d.group_by} of {t.name} is not a number, so it cannot be split into {'bands' if d.group_bands else 'steps'}")
    if d.uses() and _dated(t, d):
        raise ActionError(f"{d.title} gives a date, so it cannot be put together with other metrics")
    grouped = {p["name"]: held for p in t.properties if (held := lists.fields(p.get("type")))}
    if by := next((p for p in (d.group_by, d.then_by) if p in grouped), None):
        raise ActionError(f"{by} of {t.name} holds groups of fields, so nothing can be split by it")
    if by := next((p["name"] for p in t.properties if p["name"] in (d.group_by, d.then_by) and p.get("type") == areas.KIND), None):
        raise ActionError(f"{by} of {t.name} holds areas, so nothing can be split by it. Split by their names")
    links = G._link_type_map(conn, ws)
    for c in d.conditions:
        if c.part and c.part not in grouped.get(c.property or "", {}):
            has = ", ".join(grouped.get(c.property or "", {}))
            raise ActionError(f"{c.property} of {t.name} has no field {c.part}" + (f". It has {has}" if has else ""))
        lt = links.get(c.link_type_id or "")
        if c.link_type_id and t.is_interface:
            if c.link_type_id not in t.link_names:
                raise ActionError(f"{c.link_type_id!r} is not a shared link of {t.name}. Add it to the interface first")
        elif c.link_type_id and (lt is None or t.id not in (lt["source_type_id"], lt["target_type_id"])):
            raise ActionError(f"A condition uses a link type that does not touch {t.name}")
        if c.query:
            from . import by_query  # it builds on this module
            by_query.check(conn, ws, c)
        if c.function:
            from . import asking  # it builds on this module
            every = G._type_map(conn, ws)
            asking.check_list(conn, ws, c.function, c.inputs, [every[tid]["name"] for tid in t.type_ids])
    return t


def _dated(t: I.Target, d: MeasureDefinition) -> str | None:
    """The kind of date that the result is, or None if it is a number. A date times a number is nothing."""
    if d.aggregate not in OF_DATES or d.times:
        return None
    return next((p["type"] for p in t.properties if p["name"] == d.property and p.get("type") in DATED), None)


Way = tuple[tuple[str, str], ...]  # from an object to the chosen one: link types, each with the end it is left from, "source" or "target"


@dataclass(frozen=True)
class Of:
    """Only one chosen object, or only the objects linked to it, directly or over others."""
    object_id: str
    ways: tuple[Way, ...] = ()

    @property
    def link_type_ids(self) -> set[str]:
        return {lt for way in self.ways for lt, _ in way}

    def ids(self, conn: Connection, ws: str, past: tuple[Past, date] | None) -> set[str]:
        out: set[str] = set() if self.ways else {self.object_id}
        for way in self.ways:
            found = {self.object_id}
            for lt, own in reversed(way):
                found = self._before(conn, ws, lt, own, found, past)
            out |= found
        return out

    @staticmethod
    def _before(conn: Connection, ws: str, lt: str, own: str, to: set[str], past: tuple[Past, date] | None, known: bool = False) -> set[str]:
        """The objects at the end ``own`` of links that lead to one of ``to``. With ``known``, not those that are only referred to, now."""
        if past:
            return {(s, t)[own == "target"] for s, t in past[0].pairs(end_of(past[1]), lt) if (s, t)[own == "source"] in to}
        k, every = T.links.c, sorted(to)
        a, b = (k.source_id, k.target_id) if own == "source" else (k.target_id, k.source_id)
        there = sa.select(a, b).join(T.objects, T.objects.c.id == a).where(
            k.workspace_id == ws, k.link_type_id == lt, k.status == "active", T.objects.c.status == "active",
            *([T.objects.c.is_stub.is_(False)] if known else []))
        if len(every) > MANY:  # reading every link once is then much faster than asking for them in parts
            return {i for i, end in conn.execute(there) if end in to}
        return {i for n in range(0, len(every), 500) for i, _ in conn.execute(there.where(b.in_(every[n:n + 500])))}


@dataclass
class _Formula:
    """A metric with the metrics it adds, takes away and is divided by, all split into the same groups."""
    d: MeasureDefinition
    parts: list[tuple[str, _Formula]]
    of: Of | None = None


KEPT = "A security label keeps a metric or rule from you that this needs"


def _formula(conn: Connection, ws: str, d: MeasureDefinition, view: View, path: tuple[str, ...] = (),
             count: Counter | None = None, only: list[Condition] | None = None,
             of: Callable[[MeasureDefinition], Of] | None = None) -> _Formula:
    """Everything that ``d`` is worked out from, each part also under the conditions ``only``, and over the objects ``of`` says.

    The references of ``d`` itself must already be checked."""
    path, count, parts = (*path, d.name), Counter() if count is None else count, []
    for role, name in d.uses():
        if name in path:
            raise ActionError(f"{name!r} is worked out from {d.name!r}, so one of them cannot use the other")
        count["parts"] += 1
        if count["parts"] > MAX_PARTS:
            raise ActionError(f"It is worked out from more than {MAX_PARTS} other metrics")
        if name in view.measures:
            raise ActionError(KEPT, 403)
        found = _saved(conn, ws, name)
        if found is None or found[0].kind != "metric":
            raise ActionError(f"There is no metric named {name!r} to {DOES[role]}")
        part = found[0]
        if part.over:
            raise ActionError(f"{part.title} is itself divided by another metric, so "
                              + ("nothing can be divided by it" if role == "over" else f"it is not an amount to {DOES[role]}"))
        if d.group_by and part.object_type_id != d.object_type_id:
            raise ActionError(f"{part.title} is about other objects, so the result cannot be split into groups")
        part = part.model_copy(update={**d.split(), "conditions": [*part.conditions, *(only or [])]})
        if _dated(_check_references(conn, ws, part, view), part):
            raise ActionError(f"{part.title} gives a date, so there is nothing to {DOES[role]}")
        parts.append((role, _formula(conn, ws, part, view, path, count, only, of)))
    return _Formula(d, parts, of(d) if of else None)


def parts_of(d: MeasureDefinition, saved: dict[str, MeasureDefinition], seen: frozenset[str] = frozenset()) -> list[MeasureDefinition]:
    """Every metric ``d`` is worked out from, however deep, for a reader who only wants to know what it reads."""
    out: list[MeasureDefinition] = []
    for _, name in d.uses():
        if name in saved and name not in seen | {d.name}:
            part = saved[name].model_copy(update=d.split())
            out += [part, *parts_of(part, saved, seen | {d.name})]
    return out


# --------------------------------------------------------------------------- evaluation
def worked_out(made: F.Calculated, wanted: Collection[str], currency: bool = True) -> list[str]:
    """The formulas that ``_matching`` works out: those that are ``wanted``, and what says the currency."""
    return [n for n in made.ready if n in wanted or currency and CURRENCY.fullmatch(n)]


# What ``node_view`` and the callers of ``_matching`` read. The rest, times above all, takes as long again to take apart.
_READ = [T.objects.c[n] for n in ("id", "object_type_id", "key_value", "title", "properties", "conflicts", "status", "version",
                                  "source_count", "is_stub")]


_Parts = dict[str, list[tuple[str, Callable[[Any], bool]]]]


def _asked(d: MeasureDefinition, today: date) -> tuple[list[tuple[Condition, Any]], _Parts]:
    """The conditions with what they compare with on that day, and apart from them those on a field of a list of groups."""
    tests = [(c, c.value if c.days_from_today is None else (today + timedelta(days=c.days_from_today)).isoformat())
             for c in d.conditions if not c.by_list()]
    of_parts: _Parts = defaultdict(list)
    for c, v in tests:
        if c.part and c.property:
            of_parts[c.property].append((c.part, partial(_holds, c.op, v)))
    return [(c, v) for c, v in tests if not c.part], of_parts


def _matching(conn: Connection, ws: str, d: MeasureDefinition, t: I.Target, left_out: Counter,
              only: str | None = None, past: tuple[Past, date] | None = None, seen: Rows = EVERY_ROW, also: Iterable[str] = (),
              of: Of | None = None, first: int | None = None, ordered: bool = False) -> Iterator[tuple[sa.Row | State, dict]]:
    """Each object (or just ``only``) that meets the conditions, with its properties under the names the definition uses.

    ``also`` names formulas to work out besides those it uses. With ``past``, the objects are those known at the end of that day, and "today" in a condition is that day.
    ``first`` reads only so many objects, before those that do not meet the conditions are left out. Of a past that was read quickly
    these are only the objects that changed, unless ``ordered`` asks for all.
    """
    today = past[1] if past else T.now().date()
    made = t.calculated
    wanted = {*d.properties(), *also}
    # On a past day only what _History has read is there to work a currency out from.
    formulas = worked_out(made, wanted, past is None or d.aggregate in OF_AMOUNTS) if made else []
    if made and seen.limited and made.linked_of(formulas):  # they can lead to objects outside ``seen``
        raise ActionError("It reads linked records")
    among = of.ids(conn, ws, past) if of else None
    tests, of_parts = _asked(d, today)
    degree = past[0].degree(end_of(today)) if past else {
        (lt, way): Counter({oid: n for oid, n in conn.execute(sa.select(end, sa.func.count()).where(
            T.links.c.workspace_id == ws, T.links.c.link_type_id == lt, T.links.c.status == "active",
            *([end == only] if only else [end.in_(among)] if among is not None and len(among) <= 500 else [])).group_by(end))})
        for lt in link_types(t, d) for way, end in (("out", T.links.c.source_id), ("in", T.links.c.target_id))}
    if past and any(c.by_list() for c in d.conditions):
        raise ActionError(f"Nothing is known before today: {ONLY_TODAY}", 404)
    listed_by = [(_listed(conn, ws, c), c.op == "in") for c in d.conditions if c.by_list()]
    worth = None if past and not ordered or only else narrow.where(
        conn, t.maps, [(c.property, c.op, v) for c, v in tests if c.property], made.ready if made else ())
    rows = past[0].in_order(end_of(today), worth, first) if past and ordered else past[0].objects(end_of(today)) if past else conn.execute(sa.select(*_READ).where(
        T.objects.c.workspace_id == ws, T.objects.c.object_type_id.in_(t.type_ids),
        T.objects.c.status == "active", *([T.objects.c.id == only] if only else []), *([worth] if worth is not None else []),
        *([T.objects.c.id.in_(among)] if among is not None and len(among) <= 500 else []),
        *([seen.where()] if seen.limited else [])).order_by(T.objects.c.title, T.objects.c.id).limit(first))
    these: Iterable[sa.Row | State] = [*rows] if first else rows
    found = L.load(conn, ws, made, formulas, today, [only] if only else [o.id for o in these] if first else among, past) if made and formulas else None
    for o in these:
        if among is not None and o.id not in among:
            continue
        if o.is_stub:  # only referred to by another record, so its properties are unknown, not empty
            left_out["referenced_only"] += 1
            continue
        if any((o.id in listed) != wanted_there for listed, wanted_there in listed_by):
            continue
        props = t.read(o.object_type_id, o.properties)
        if made and found:
            props = {**props, **made.values(props, formulas, today, found.of(o.id))}
        if all(compare(_left(c, props, degree, o, t), c.op, v) for c, v in tests) and all(
                lists.meets(props.get(p), asked) for p, asked in of_parts.items()):
            yield o, props


def after(conn: Connection, ws: str, d: MeasureDefinition, t: I.Target, last: str, size: int, seen: Rows = EVERY_ROW) -> list[str]:
    """The next ids after ``last`` that may meet the conditions, so that a long list can be read in parts and each part is quick.
    An object that is only referred to has no properties and is not among them."""
    o, today = T.objects.c, T.now().date()
    worth = narrow.where(conn, t.maps, [(c.property, c.op, c.value if c.days_from_today is None else (today + timedelta(days=c.days_from_today)).isoformat())
                                        for c in d.conditions if c.property and not c.part], t.calculated.ready if t.calculated else ())
    return [*conn.execute(sa.select(o.id).where(
        o.workspace_id == ws, o.object_type_id.in_(t.type_ids), o.status == "active", o.is_stub.is_(False), o.id > last,
        *([seen.where()] if seen.limited else []), *([worth] if worth is not None else [])).order_by(o.id).limit(size)).scalars()]


def _holds(op: str, right: Any, left: Any) -> bool:
    return compare(left, op, right)


def _listed(conn: Connection, ws: str, c: Condition) -> set[str]:
    """The ids that the saved query or the function of a condition gives."""
    if c.function:
        from . import asking  # it builds on this module
        return asking.ids(conn, ws, c.function, c.inputs)
    from . import by_query  # it builds on this module
    return by_query.ids(conn, ws, c)


def link_types(t: I.Target, d: MeasureDefinition) -> set[str]:
    """The link types whose links the conditions count, on any of the object types."""
    return {w.link_type_id for c in d.conditions if c.link_type_id for tid in t.type_ids if (w := t.way(tid, c.link_type_id))}


def _left(c: Condition, props: dict, degree: dict[tuple[str, str], Counter], o: sa.Row | State, t: I.Target):
    if c.property:
        return props.get(c.property)
    own = t.way(o.object_type_id, c.link_type_id or "")
    n = sum(degree[own.link_type_id, way][o.id] for way in ("out", "in") if own.direction in (None, way)) if own else 0
    return _links(c, n)


def _links(c: Condition, n: int) -> int | None:
    return None if n == 0 and c.op in ("is_set", "is_empty") else n  # "is empty" means "has no such link"


EXACT = Context(prec=1000)  # for a total: two products of numbers can be 120 digits apart, and the larger one may cancel out later


class _Values:
    """The values of one group. For most results their number, total and ends are enough, and the values are not kept."""
    __slots__ = ("n", "total", "low", "high", "each")

    def __init__(self) -> None:
        self.n, self.total = 0, Decimal(0)
        self.low: Decimal | None = None
        self.high: Decimal | None = None
        self.each: list = []

    def add(self, n: int, v: Any, added: tuple[Decimal, Decimal, Decimal] | None, keep: bool, numbers: bool) -> None:
        """``n`` times ``v``, or ``n`` values of which the total, the smallest and the largest are known."""
        self.n += n
        if keep:
            self.each.extend([v] * n)
        elif numbers:
            total, low, high = added or (EXACT.multiply(v, Decimal(n)), v, v)
            self.total = EXACT.add(self.total, total)  # exact, so the order in which they come changes nothing
            self.low = low if self.low is None else min(self.low, low)
            self.high = high if self.high is None else max(self.high, high)


def _percentile(values: list[Decimal], place: int) -> Decimal:
    """The value that ``place`` of a hundred are at or below. Between two values it is on the line from one to the other, as in a spreadsheet."""
    ranked = sorted(values)
    whole, part = divmod((len(ranked) - 1) * place, 100)
    if not part:
        return ranked[whole]
    with localcontext(WIDE):  # the usual 28 digits are too few for a long number
        return ranked[whole] + (ranked[whole + 1] - ranked[whole]) * part / 100


def _moment(v: Any) -> Decimal | None:
    """A date as a number, to compare and average it: microseconds since the first day there is."""
    at = series.moment(v)
    return None if at is None else Decimal((at - datetime.min) // MICRO)


def _as_date(d: MeasureDefinition, values: list, kind: str) -> str | None:
    """The smallest, largest, average or middle date. One in between two is the nearest day, or the nearest second of a time."""
    if not values:
        return None
    n = min(values) if d.aggregate == "min" else max(values) if d.aggregate == "max" else _percentile(values, d.percentile) if d.percentile \
        else sum(values, Decimal(0)) / len(values)
    unit = Decimal(timedelta(days=1) / MICRO if kind == "date" else 1 if d.aggregate in ("min", "max") else 1_000_000)
    at_most = (datetime.max - datetime.min) // MICRO
    n = int(_rounded(n / unit, "1") * unit)
    if n > at_most:  # a middle in the last second there is, which has no next one
        n = at_most // 1_000_000 * 1_000_000
    at = datetime.min + n * MICRO
    return at.date().isoformat() if kind == "date" else at.isoformat()


def _aggregate(d: MeasureDefinition, values: _Values) -> int | float | str | None:
    kind = d.aggregate
    if kind == "count":
        return values.n
    if kind == "count_distinct":
        return len({str(v).strip().casefold() for v in lists.flat(values.each)})
    if not values.n:
        return None
    if d.percentile:
        return _plain(_rounded(_percentile(values.each, d.percentile), "0.0001"))
    if kind == "avg":
        return _plain(_rounded(WIDE.divide(values.total, Decimal(values.n)), "0.0001"))
    return _plain(values.total if kind == "sum" else values.low if kind == "min" else values.high)


ALIKE = 5  # objects that are read together in about the time that one takes on its own
SOME = 5_000  # objects for which linked records are looked for one by one; for more, all links are read
FIRST = 200  # objects read to show some of them; all are read if too few of these count


def _many(conn: Connection, ws: str, t: I.Target, links: list[str]) -> bool:
    """Whether the objects have so many links that hardly two of them are linked to the same ones, as customers and their invoices."""
    def n(table: sa.Table, *of: Any) -> int:
        return conn.execute(sa.select(sa.func.count()).select_from(table).where(table.c.workspace_id == ws, table.c.status == "active", *of)).scalar_one()
    k = T.links.c
    return n(T.links, k.link_type_id.in_(links)) > 2 * len(links) * n(T.objects, T.objects.c.object_type_id.in_(t.type_ids))


def _by_day(d: MeasureDefinition) -> bool:
    return any(c.days_from_today is not None for c in d.conditions)


def _together(conn: Connection, ws: str, d: MeasureDefinition, t: I.Target, left_out: Counter, currency: str | None,
              seen: Rows, past: tuple[Past, date] | None = None) -> Iterator[by_value.Alike] | None:
    """The same objects as from ``_matching``, those that are alike at once, or None if each has to be looked at on its own.
    On a past day these are the objects that never changed, if the past was read quickly."""
    if past and past[0].changed is None or any(c.by_list() for c in d.conditions):
        return None
    made, today = t.calculated, past[1] if past else T.now().date()
    formulas = worked_out(made, d.properties()) if made else []
    linked = [*made.linked_of(formulas).values()] if made else []
    follows = list(dict.fromkeys((s.way.link_type_id, s.way.own) for s in linked if isinstance(s, L.Linked)))
    if linked and (seen.limited or not all(isinstance(s, L.Linked) for s in linked) or _many(conn, ws, t, [link for link, _ in follows])):
        return None
    numbers = {p["name"] for p in t.properties if p.get("type") in ("integer", "decimal")}.difference(formulas)
    tests, of_parts = _asked(d, today)
    ways = list(dict.fromkeys(c.link_type_id for c, _ in tests if c.link_type_id))
    inside = [i for i, (c, v) in enumerate(tests) if c.property in numbers and c.op in ("eq", "ne", "gt", "gte", "lt", "lte") and _number(v) is not None]
    adds = d.aggregate in ("sum", "avg", "min", "max") and not _dated(t, d) and not {d.property, d.times}.intersection(formulas)
    add = [p for p in (d.property, d.times) if p] if adds else []
    whole = {p for p in (d.group_by, d.then_by, currency, *of_parts, *(c.property for i, (c, _) in enumerate(tests) if i not in inside)) if p}
    if d.property and not adds:
        whole |= {p for p in (d.property, d.times) if p}
    if made and formulas:  # records with the same values of what a formula uses have the same result, so it is worked out once for them
        whole = whole.difference(formulas).union(*(made.needs[n] for n in formulas))
    if not by_value.possible(conn, t, whole.union(d.properties()).difference(formulas)):
        return None
    left = inside if conn.dialect.name == "postgresql" else []  # what the database compares anyway
    worth = narrow.where(conn, t.maps, [(c.property, c.op, v) for i, (c, v) in enumerate(tests) if c.property and i not in left], t.calculated.ready if t.calculated else ())

    def read(there: tuple[list[Any], Any, Any] | None = None) -> Iterable[by_value.Alike]:
        return by_value.read(conn, ws, t, sorted(whole), seen, worth, add, [
            (tests[i][0].property or "", tests[i][0].op, tests[i][1]) for i in inside], [{tid: t.way(tid, w) for tid in t.type_ids} for w in ways], follows, there)

    def then(p: Past, day: date) -> Iterable[by_value.Alike]:
        """What is asked is the same for every day, unless a condition is about today. Then one look is enough for all of them."""
        days = p.asked if day in p.asked and not _by_day(d) else [day]
        if p.unchanged_on is None or p.unchanged_on[0] != days:
            p.unchanged_on = days, [*read(p.unchanged(days))]
        i = days.index(day)
        return (a for a in p.unchanged_on[1] if a.during[0] <= i < a.during[1])

    def found() -> Iterator[by_value.Alike]:
        alike: Iterable[by_value.Alike] = then(*past) if past else read()
        if made and linked:
            alike = [*alike]
            ones = [a.one for a in alike if a.one and not a.is_stub]
            further = L.load(conn, ws, made, formulas, today, ones if len(ones) <= SOME else None)
        for a in alike:
            if a.is_stub:  # as in ``_matching``
                left_out["referenced_only"] += a.n
                continue
            if made and formulas:
                a.props = {**a.props, **made.values(a.props, formulas, today, further.of(a.one or "") if linked else None)}
            known = {i: a.holds[at] for at, i in enumerate(inside) if at in a.holds}
            have = dict(zip(ways, a.links))
            if all(known[i] if i in known else compare(a.props.get(c.property) if c.property else _links(c, have[c.link_type_id or ""]), c.op, v) for i, (c, v) in enumerate(tests)) and all(
                    lists.meets(a.props.get(p), asked) for p, asked in of_parts.items()):
                yield a
    return found()


def evaluate(conn: Connection, ws: str, d: MeasureDefinition, sample: int = 0,
             past: tuple[Past, date] | None = None, view: View | None = None, seen: Rows = EVERY_ROW) -> dict:
    """What ``_tally`` finds for a metric or rule that uses no other metric."""
    return _public(_tally(conn, ws, d, sample, past, view, seen))


def _public(result: dict) -> dict:
    return {k: v for k, v in result.items() if not k.startswith("_")}


def _money(result: dict, some: str = "more than one currency") -> str:
    """The currencies of a result, or ``some`` if the reader may not see that property."""
    return ", ".join(sorted(result["_currencies"])) if result["_named"] else some


def _divide(top: dict, base: MeasureDefinition, bottom: dict) -> dict:
    """One result over another. The parts stay visible, and nothing is ever divided by zero."""
    def ratio(a, b) -> int | float | str | None:
        x, y = _number(a), _number(b)
        return None if x is None or not y else _plain(_rounded(x / y, "0.000001"))
    out = {**top, "value": ratio(top["value"], bottom["value"]), "divided": top["value"],
           "over": {"name": base.name, "title": base.title,
                    **{k: bottom[k] for k in PART}}, "_named": top["_named"] and bottom["_named"]}
    a, b = top["_currencies"], bottom["_currencies"]
    if not out["warning"] and bottom["warning"]:
        out["warning"], out["_warning"] = f"{base.title}: {bottom['warning']}", bottom["_warning"]
    elif not out["warning"] and a and b and a != b:
        out["warning"] = out["_warning"] = ("This divides amounts in one currency by amounts in another" if not out["_named"] else
                                            f"This divides amounts in {_money(top)} by amounts in {_money(bottom)}")
    def split(over: list[dict], under: list[dict]) -> list[dict]:
        parts = {g["group"]: g["value"] for g in under}
        # A group that only the second metric has is a real zero: none of its objects met the conditions.
        rows = {**({g: {"group": g, "value": 0, "objects": 0} for g in parts} if top["_adds_up"] else {}), **{g["group"]: g for g in over}}
        return [{**g, "value": ratio(g["value"], parts.get(k))} for k, g in rows.items()]
    if "_splits" in top:
        _show_groups(out, {k: split(v, bottom["_splits"][k]) for k, v in top["_splits"].items()}, False)
    return out


def _add(own: dict, terms: list[tuple[str, MeasureDefinition, dict]]) -> dict:
    """A metric with others added or taken away. A sum over no objects counts as zero, a missing average does not."""
    results = [own, *(r for _, _, r in terms)]
    signs = [1, *(-1 if role == "minus" else 1 for role, _, _ in terms)]

    def total(values: list) -> int | float | str | None:
        numbers = [_number(v) for v in values]
        if all(n is None for n in numbers) or any(n is None and not r["_adds_up"] for n, r in zip(numbers, results)):
            return None
        return _plain(sum((k * n for k, n in zip(signs, numbers) if n is not None), Decimal(0)))
    used = [r["_currencies"] for r in results if r["_currencies"]]
    out = {**own, "value": total([r["value"] for r in results]), "own": own["value"], "_adds_up": all(r["_adds_up"] for r in results),
           "_currencies": set().union(*used), "_named": all(r["_named"] for r in results), "parts": [{"role": role, "name": d.name, "title": d.title,
                                                         **{k: r[k] for k in PART}} for role, d, r in terms]}
    if not out["warning"]:
        out["warning"], out["_warning"] = next(((f"{d.title}: {r['warning']}", r["_warning"]) for _, d, r in terms if r["warning"]),
                                               (None, None))
    if not out["warning"] and len(out["_currencies"]) > 1:
        out["warning"] = out["_warning"] = f"This puts together amounts in {_money(out)}"
    def together(name: str) -> list[dict]:
        split = [{g["group"]: g for g in r["_splits"][name]} for r in results]
        return [{"group": k, "value": total([s[k]["value"] if k in s else None for s in split]),
                 "objects": split[0][k]["objects"] if k in split[0] else 0} for k in dict.fromkeys(k for s in split for k in s)]
    if "_splits" in own:
        _show_groups(out, {k: together(k) for k in own["_splits"]}, out["_adds_up"])
    return out


def _put_together(own: dict, parts: list[tuple[str, MeasureDefinition, dict]]) -> dict:
    """The metric's own result with its parts: add and take away first, then divide."""
    terms = [p for p in parts if p[0] != "over"]
    out = _add(own, terms) if terms else own
    for role, d, r in parts:
        if role == "over":
            out = _divide(out, d, r)
    return out


def _show_groups(out: dict, found: dict[str, list[dict]], adds_up: bool, every: bool = False) -> None:
    """Put the groups in order and show the first ones, or ``every`` one. A second split has its own totals, and a table with
    a row for each group. ``adds_up`` says that nothing in a group is a zero, and not a value that is missing."""
    d: MeasureDefinition = out["_d"]
    out["_splits"], nothing = found, 0 if adds_up else None
    if d.group_every:
        have = {g["group"]: g for g in found["groups"]}
        names = splits.between([n for n in have if n is not None], d.group_every, d.year_starts or 1)
        rows = [have.get(n) or {"group": n, "value": nothing, "objects": 0} for n in names]
        today = splits.period(out["as_of"], d.group_every, d.year_starts or 1) or ""
        out["so_far"] = [g for g in rows if g["group"] <= today][-3:]  # not those still to come, as with a due date
        left = 0 if every else max(0, len(rows) - MAX_GROUPS)  # the latest ones are shown
        shown, out["groups_hidden"] = rows[left:] + ([have[None]] if None in have else []), left
    elif d.group_bands:  # every one, in order, also those with nothing in them
        have = {g["group"]: g for g in found["groups"]}
        shown = [have.get(n) or {"group": n, "value": nothing, "objects": 0} for n in splits.bands(d.group_bands)] + (
            [have[None]] if None in have else [])
        out["groups_hidden"] = 0
    elif d.group_width:  # the lowest ones are shown
        have = {g["group"]: g for g in found["groups"]}
        rows = [have.get(n) or {"group": n, "value": nothing, "objects": 0} for n in splits.steps([n for n in have if n is not None], d.group_width)]
        shown = (rows if every else rows[:MAX_GROUPS]) + ([have[None]] if None in have else [])
        out["groups_hidden"] = 0 if every else max(0, len(rows) - MAX_GROUPS)
    else:
        rows = _ranked(found["groups"])
        shown = rows if every else rows[:MAX_GROUPS]
        out["groups_hidden"] = len(rows) - len(shown)
    out["groups"] = shown
    if d.then_by:
        columns = _ranked(found["columns"])
        out["columns"] = columns if every else columns[:MAX_COLUMNS]
        out["columns_hidden"] = len(columns) - len(out["columns"])
        cells = {g["group"]: g["value"] for g in found["cells"]}
        if every:  # only those that hold something: with thousands of rows and columns nearly all are empty
            out["filled"] = [[g, c, v] for (g, c), v in sorted(cells.items(), key=lambda x: str(x[0]))]
            out.pop("cells", None)
            return
        out["cells"] = [[cells.get((g["group"], c["group"]), nothing) for c in out["columns"]] for g in shown]


def _ranked(groups: list[dict]) -> list[dict]:
    return sorted(groups, key=lambda x: (-(_number(x["value"]) or Decimal(0)), str(x["group"])))


@CF.one_answer()
def current(conn: Connection, ws: str, d: MeasureDefinition, view: View, sample: int = 0, every_group: bool = False,
            seen: Rows = EVERY_ROW, only: list[Condition] | None = None, of: Callable[[MeasureDefinition], Of] | None = None) -> dict:
    """The value now over the objects in ``seen``, worked out with the other metrics it uses.

    Its own references must already be checked."""
    def work(f: _Formula, sample: int) -> dict:
        if seen.limited and any(c.link_type_id for c in f.d.conditions):  # they can lead to objects outside ``seen``
            raise ActionError("It counts links")
        if seen.limited and any(c.by_list() for c in f.d.conditions):
            raise ActionError("It uses a saved query or a function")
        for _, p in f.parts:  # it would count as nothing, and the number would look right
            if seen.limited and ((about := I.target(conn, ws, p.d.object_type_id)) is None or seen.types.isdisjoint(about.type_ids)):
                raise ActionError("It is made with objects that they do not see")
        return _put_together(_tally(conn, ws, f.d, sample, view=view, seen=seen, of=f.of), [(role, p.d, work(p, 0)) for role, p in f.parts])
    out = work(_formula(conn, ws, d, view, only=only, of=of), sample)
    if every_group and "_splits" in out:
        _show_groups(out, out["_splits"], out["_adds_up"] and not d.over, True)
    if seen.limited:  # without the title of a metric that they were not given
        out["warning"] = out["_warning"]
    return _public(out)


def _tally(conn: Connection, ws: str, d: MeasureDefinition, sample: int = 0,
           past: tuple[Past, date] | None = None, view: View | None = None, seen: Rows = EVERY_ROW, of: Of | None = None) -> dict:
    """The value now, or at the end of the day in ``past``, with how many objects made it up, how many could not
    be used, and a warning if they mix currencies."""
    types = G._type_map(conn, ws)
    # Checked again on what is read here: a formula may have been edited since, and now use something hidden.
    t = _check_references(conn, ws, d, view or EVERYTHING)
    left_out: Counter = Counter()
    groups: dict[str | None, _Values] = defaultdict(_Values)
    columns: dict[str | None, _Values] = defaultdict(_Values)
    cells: dict[tuple[str | None, str | None], _Values] = defaultdict(_Values)
    values, currencies, nodes, several = _Values(), set(), [], False
    dated = _dated(t, d)
    currency = next((p["name"] for p in t.properties
                     if CURRENCY.fullmatch(p["name"])), None)
    numbers = d.aggregate in ("sum", "avg", "min", "max") and not dated
    keep = d.aggregate != "count" and not numbers

    def value(props: dict) -> tuple[Any, str | None]:
        """What an object gives to the result, or why it gives nothing."""
        if not d.property:
            return None, None
        v, by = props.get(d.property), props.get(d.times) if d.times else 1
        if v in (None, "") or by in (None, ""):
            return None, "no_value"
        if d.aggregate != "count_distinct" and (v := _moment(v) if dated else _number(v)) is None:
            return None, "not_a_date" if dated else "not_a_number"
        if d.times:
            if (by := _number(by)) is None:
                return None, "not_a_number"
            v = WIDE.multiply(v, by)
        return v, None

    def shown(o: sa.Row | State, props: dict, v: Any) -> dict:
        return {**G.node_view(o, types), "value": _plain(v) if d.times else props.get(d.property) if d.property else None}

    alike = None if of else _together(conn, ws, d, t, left_out, currency, seen, past)
    each: Iterable[by_value.Alike | tuple[Any, dict]] = alike if alike is not None else ()
    assert alike is not None or not past or past[0].changed is None  # ``_alone`` saw to it, else most objects would be missed
    if alike is None or past:
        each = chain(each, ((o, props) for o, props in _matching(conn, ws, d, t, left_out, past=past, seen=seen, of=of)))
    for x in each:
        o, props, n, added = (None, x.props, x.n, x.added) if isinstance(x, by_value.Alike) else (x[0], x[1], 1, None)
        v, why = (None, None) if added else value(props)
        if why:
            left_out[why] += n
            continue
        into = [values]
        if currency and props.get(currency):
            currencies.add(str(props[currency]).strip().upper())
        if d.group_by:
            mine = {None if g in (None, "") else splits.period(g, d.group_every, d.year_starts or 1) if d.group_every
                    else splits.band(_number(g), d.group_bands) if d.group_bands else splits.step(_number(g), d.group_width) if d.group_width else str(g) for g in lists.each(props.get(d.group_by))}
            then = {None if g in (None, "") else str(g) for g in lists.each(props.get(d.then_by))} if d.then_by else set()
            several = several or len(mine) > 1 or len(then) > 1
            into += [*(groups[g] for g in mine), *(columns[h] for h in then), *(cells[g, h] for h in then for g in mine)]
        for one in into:
            one.add(n, v, added, keep, numbers)
        if o is not None and alike is None and len(nodes) < sample:
            nodes.append(shown(o, props, v))
    if alike is not None and sample and values.n:
        for first in (FIRST, None):
            nodes = [*islice((shown(o, props, v) for o, props in _matching(conn, ws, d, t, Counter(), past=past, seen=seen, first=first, ordered=past is not None)
                              for v, why in [value(props)] if not why), sample)]
            if len(nodes) >= min(sample, values.n):
                break

    def result(found: _Values) -> int | float | str | None:
        return _as_date(d, found.each, dated) if dated else _aggregate(d, found)
    amounts = d.aggregate in OF_AMOUNTS and not dated
    out: dict = {"value": result(values), "objects_used": values.n, "left_out": dict(left_out),
                 "_d": d, "_adds_up": d.aggregate in ("count", "sum", "count_distinct"),
                 "_named": not (view and currency and t.hides(view, currency)), "_warning": None,
                 "_currencies": currencies if amounts else set(),
                 "warning": None, "as_of": (end_of(past[1]) if past else T.now()).isoformat()}
    if len(currencies) > 1 and amounts and (d.group_by != currency or d.then_by):
        out["warning"] = out["_warning"] = f"This mixes amounts in {_money(out)}" + (
            f". Group by {currency}, or filter to one" if out["_named"] else "")
    if several and not out["warning"]:
        out["warning"] = out["_warning"] = "Some objects are in more than one group, so the groups together are more than the whole"
    if d.group_by:
        found: dict[str, dict] = {"groups": groups, **({"columns": columns, "cells": cells} if d.then_by else {})}
        _show_groups(out, {k: [{"group": g, "value": result(v), "objects": v.n} for g, v in x.items()] for k, x in found.items()}, out["_adds_up"])
    if sample:
        out["objects"] = nodes
    return out


# --------------------------------------------------------------------------- the past
def _alone(conn: Connection, t: I.Target, d: MeasureDefinition) -> bool:
    """Whether it is only about values that the objects themselves hold, under names that the database can look for."""
    return not (link_types(t, d) or any(c.by_list() for c in d.conditions) or t.calculated and worked_out(t.calculated, d.properties())) and by_value.possible(
        conn, t, {*d.properties(), *(p["name"] for p in t.properties if CURRENCY.fullmatch(p["name"]))})


class _History:
    """One measure on earlier days. The definition is today's; the objects, values and links are the ones known then."""

    def __init__(self, conn: Connection, ws: str, d: MeasureDefinition, view: View, formula: _Formula | None = None,
                 also: Iterable[str] = (), listed: bool = False):
        """``listed`` is for a list of objects, which reads each of them."""
        self.conn, self.ws, self.d, self.view = conn, ws, d, view
        t = _check_references(conn, ws, d, view)
        formula = formula or _formula(conn, ws, d, view)
        self.of = formula.of
        try:
            made = t.calculated
            money = {n for n in made.ready if CURRENCY.fullmatch(n)} if made and d.aggregate in OF_AMOUNTS else set()  # as _matching
            read = made.linked_of({*d.properties(), *also, *money}) if made else {}
            self.past = Past(conn, ws, t.type_ids, link_types(t, d) | {i for s in read.values() for x in s.reach() for i in x.follows}
                             | (self.of.link_type_ids if self.of else set()), {i for s in read.values() for x in s.reach() for i, _, _ in x.by_type()},
                             quick=not listed and self.of is None and _alone(conn, t, d) and can_be_quick(conn, ws, t.type_ids))
        except TooMuchHistory as exc:
            raise ActionError(str(exc), 413) from exc
        self.first_day = self.past.first_day
        # Values from before a rename are stored under the old name, so counting them would show a false drop.
        names = {*d.properties(), *money}
        used = {b for p in names for b in t.behind(p)}
        self.renamed = self.past.renamed_on({(tid, p if m is None else m.get(p, p)) for tid, m in t.maps.items() for p in used}
                                            | {x for p in names for x in t.linked_behind(p)})
        if self.renamed and (self.first_day is None or self.renamed[1].date() > self.first_day):
            self.first_day = self.renamed[1].date()
        else:
            self.renamed = None
        self.today_only = any(c.by_list() for c in d.conditions)
        if self.today_only:
            self.first_day, self.renamed = T.now().date(), None
        self.parts = [(role, _History(conn, ws, p.d, view, p)) for role, p in formula.parts]
        for _, h in self.parts:
            if h.first_day and (self.first_day is None or h.first_day > self.first_day or h.today_only):
                self.first_day, self.renamed, self.today_only = h.first_day, h.renamed, h.today_only

    @property
    def size(self) -> int:
        """Objects read to work out one day. Those that never changed are read once for all days, or many at a time."""
        return len(self.past.lives) + (self.past.never_changed // ALIKE if _by_day(self.d) else 0) + sum(h.size for _, h in self.parts)

    def for_days(self, days: list[date]) -> None:
        self.past.asked = days
        for _, h in self.parts:
            h.for_days(days)

    @property
    def why(self) -> str:
        """Why nothing is known before the first day."""
        if self.today_only:
            return ONLY_TODAY
        if self.renamed:
            return f"{self.renamed[0]} had another name until then"
        return "that is when DataGram first learnt of these objects"

    @CF.one_answer()
    def on(self, day: date, sample: int = 0) -> dict:
        today = T.now().date()
        if day > today:
            raise ActionError("That day has not happened yet")
        if day < today and (self.first_day is None or day < self.first_day):
            since = f"Nothing is known before {self.first_day}: {self.why}" if self.first_day else "There is no data yet"
            raise ActionError(since, 404)
        return _public(self._tally(day, sample))

    def _tally(self, day: date, sample: int) -> dict:
        top = _tally(self.conn, self.ws, self.d, sample, None if day == T.now().date() else (self.past, day), self.view, of=self.of)
        return _put_together(top, [(role, h.d, h._tally(day, 0)) for role, h in self.parts])


def _saved(conn: Connection, ws: str, name: str) -> tuple[MeasureDefinition, sa.Row] | None:
    row = conn.execute(sa.select(T.measures).where(T.measures.c.workspace_id == ws, T.measures.c.name == name)).first()
    return (MeasureDefinition.model_validate(row.definition), row) if row else None


@CF.one_answer()
def history(conn: Connection, ws: str, name: str, view: View, days: int = 30) -> dict | None:
    """The value at the end of up to 31 evenly spaced days, and now. A large type gets fewer days."""
    found = _saved(conn, ws, name)
    if found is None or name in view.measures:
        return None
    d, row = found
    past = _History(conn, ws, d, view)
    today = T.now().date()
    start = max(past.first_day or today, today - timedelta(days=days))
    most = max(6, min(MAX_POINTS, MAX_READS // max(1, past.size))) - 1
    step = max(1, -(-(today - start).days // most))
    asked = [today - timedelta(days=k) for k in range((today - start).days, -1, -1) if k % step == 0]
    if start < asked[0]:
        asked = [start, *asked]  # so that the first known day is always there
    points = []
    past.for_days([day for day in asked if day < today])
    for day in asked:
        r = past.on(day)
        points.append({"on": day.isoformat(), "value": r["value"], "objects_used": r["objects_used"],
                       "left_out": r["left_out"], "warning": r["warning"]})
    return {"name": d.name, "title": d.title, "kind": d.kind, "percent": d.percent, "version": row.version, "days": days, "points": points,
            "first_day": past.first_day.isoformat() if past.first_day else None,
            "note": f"There is no past to show: {past.why}" if past.today_only else f"Nothing is known before {past.first_day}: {past.why}" if past.first_day and past.first_day > today - timedelta(days=days) else None,
            **({"today_only": True} if past.today_only else {})}


def say_history(h: dict) -> str:
    """One or two plain sentences for how a measure moved."""
    known = [p for p in h["points"] if p["value"] is not None]
    if len(known) < 2:
        return f"{h['title']}: there is no earlier value to compare with. {h['note'] or 'No past day has a usable value'}."
    first, last = known[0], known[-1]
    pc = h["percent"]
    text = f"{h['title']}: {_shown(first['value'], pc)} on {first['on']}, {_shown(last['value'], pc)} on {last['on']}"
    a, b = _number(first["value"]), _number(last["value"])
    if a is not None and b is not None:
        text += " (no change)" if a == b else f" ({'up' if b > a else 'down'} {_shown(_plain(abs(b - a)), pc, ' points')})"
        top = max(known, key=lambda p: _number(p["value"]) or Decimal(0))
        if top["value"] not in (first["value"], last["value"]):
            text += f". The highest was {_shown(top['value'], pc)} on {top['on']}"
    warning = next((p["warning"] for p in reversed(known) if p["warning"]), None)
    return text + "." + (f" {warning}." if warning else "") + (f" {h['note']}." if h["note"] else "")


def _shown(v: int | float | str | None, percent: bool = False, unit: str = "%") -> str:
    if v is None:
        return "nothing"
    if percent and (n := _number(v)) is not None:
        return f"{_plain(_rounded(n * 100, '0.01')):,}{unit}"
    return f"{v:,}" if isinstance(v, (int, float)) else str(v)


# --------------------------------------------------------------------------- definitions
def save(conn: Connection, ws: str, d: MeasureDefinition, user: dict, view: View) -> str:
    if d.name in view.measures:
        raise ActionError(f"Something else already uses the name {d.name!r}", 409)
    if any(c.function for c in d.conditions):
        CF.hold_all(conn, ws)  # nobody changes or deletes one until this is saved
    t = _check_references(conn, ws, d, view)
    _formula(conn, ws, d, view)
    if asked := [c for c in d.conditions if c.by_list()]:
        if any(c.query for c in asked):
            from .saved_sql import _lock  # it builds on this module
            _lock(conn, ws)  # none of them is deleted meanwhile
        for c in asked:
            _listed(conn, ws, c)  # says now what would otherwise only show on the page
    if d.over and (users := used_by(conn, ws, d.name)):
        raise ActionError(f"{users[0]} uses this metric, so this one cannot be divided too", 409)
    m = T.measures
    old = conn.execute(sa.select(m).where(m.c.workspace_id == ws, m.c.name == d.name)).first()
    if old and old.kind != d.kind:
        raise ActionError(f"A {old.kind} already uses the name {d.name!r}", 409)
    values = {"title": d.title, "object_type_id": d.object_type_id, "definition": stored(d),
              "updated_at": T.now()}
    if old:
        mid = old.id
        conn.execute(m.update().where(m.c.id == mid).values(version=old.version + 1, **values))
    else:
        mid = T.new_id("ms")
        conn.execute(m.insert().values(id=mid, workspace_id=ws, kind=d.kind, name=d.name, version=1,
                                       created_by=user["id"], created_at=T.now(), **values))
    _record_ontology_change(conn, ws, {"op": f"{'update' if old else 'create'}_{d.kind}", "type": t.name,
                                       "name": d.name}, actor=user["email"])
    return mid


def stored(d: MeasureDefinition) -> dict:
    """As saved. A metric without the newer parts stays readable for a DataGram from before they existed."""
    return {k: v for k, v in d.model_dump(mode="json").items() if v or k not in ("plus", "minus", "times", "percentile", "group_every", "year_starts", "group_bands", "group_width", "then_by")}


def asking(conn: Connection, ws: str, qid: str) -> list[str]:
    """Titles of the metrics and rules with a condition that this saved query answers."""
    m = T.measures.c
    return [r.title for r in conn.execute(sa.select(m.title, m.definition).where(m.workspace_id == ws).order_by(m.title))
            if any(c.get("query") == qid for c in r.definition.get("conditions", ()))]


def told(change: dict, known: Container[str], view: View, sees_all: bool) -> bool:
    """Whether a reader may know of this change of the ontology, by what it says of a metric or rule. Nobody can tell any more which folder
    a deleted one was in, and so not which label covered it. A retired action stays in its folder."""
    if str(change.get("op")).endswith("_action_type"):
        return change.get("name") not in view.actions
    return not str(change.get("op")).endswith(("_metric", "_rule")) or change.get("name") not in view.measures and (sees_all or change.get("name") in known)


def used_by(conn: Connection, ws: str, name: str) -> list[str]:
    """Titles of the metrics that add, take away or divide by ``name``."""
    m = T.measures.c
    return [r.title for r in conn.execute(sa.select(m.title, m.definition).where(
        m.workspace_id == ws, m.kind == "metric").order_by(m.title)) if name in (r.definition.get("over"), *r.definition.get("plus", ()), *r.definition.get("minus", ()))]


def list_measures(conn: Connection, ws: str, view: View, name: str | None = None, sample: int = 0,
                  day: date | None = None, every_group: bool = False) -> list[dict]:
    """Each measure with its value now, or at the end of ``day``. ``every_group`` lifts the limit on groups."""
    m = T.measures
    q = sa.select(m).where(m.c.workspace_id == ws)
    if name:
        q = q.where(m.c.name == name)
    names = {k: t["name"] for k, t in G._type_map(conn, ws).items()} | {i["id"]: i["name"] for i in I.list_interfaces(conn, ws)}
    saved = {r.name: MeasureDefinition.model_validate(r.definition) for r in conn.execute(
        sa.select(m.c.name, m.c.definition).where(m.c.workspace_id == ws))}
    out, reaching, shown = [], F.reaching(conn, ws), formats.listed(conn, ws, view)
    for r in conn.execute(q.order_by(m.c.kind, m.c.title)).mappings().all():
        if r["name"] in view.measures:
            continue
        item = {**r["definition"], "id": r["id"], "version": r["version"],
                "object_type": names.get(r["object_type_id"]), "result": None, "problem": None}
        d = MeasureDefinition.model_validate(r["definition"])
        if fmt := formats.of_measure(d, shown):
            item["format"] = fmt
        item["counts_links"] = counts_links(d, saved, reaching)  # then a limited member cannot get it
        try:  # a property or link type may have been renamed since; say so instead of showing a wrong number
            _check_references(conn, ws, d, view)
            item["result"] = _History(conn, ws, d, view).on(day, sample) if day else \
                current(conn, ws, d, view, sample, every_group)
        except ActionError as exc:
            item["problem"] = str(exc) if exc.status == 403 or day else f"{exc}. Edit or delete this {d.kind}"
        out.append(item)
    return out


def counts_links(d: MeasureDefinition, saved: dict[str, MeasureDefinition], reaching: Container[tuple[str, str]]) -> bool:
    """Whether it reads links, itself, with a saved query, a function or through a formula in ``reaching``."""
    every = (d, *parts_of(d, saved))
    return any(c.link_type_id or c.by_list() for x in every for c in x.conditions) or any((x.object_type_id, p) in reaching for x in every for p in x.properties())


def may_give(conn: Connection, ws: str, names: list[str]) -> list[str]:
    """The ids of metrics and rules that a limited member can get. They count nothing outside that member's objects."""
    m = T.measures.c
    rows = {r.name: r for r in conn.execute(sa.select(m.id, m.name, m.title, m.definition).where(m.workspace_id == ws))}
    saved, reaching = {k: MeasureDefinition.model_validate(r.definition) for k, r in rows.items()}, F.reaching(conn, ws)
    for n in names:
        if n not in rows:
            raise ValueError(f"There is no metric or rule named {n!r}")
        if counts_links(saved[n], saved, reaching):
            raise ValueError(f"{rows[n].title} counts links or uses a saved query or a function, and those can lead to objects they do not see")
    return [rows[n].id for n in dict.fromkeys(names)]


def give(conn: Connection, ws: str, user_id: str, ids: list[str]) -> None:
    g = T.member_measures
    conn.execute(g.delete().where(g.c.workspace_id == ws, g.c.user_id == user_id))
    if ids:
        conn.execute(g.insert(), [{"workspace_id": ws, "user_id": user_id, "measure_id": i} for i in ids])


def granted(conn: Connection, ws: str) -> dict[str, list[str]]:
    g, m, out = T.member_measures.c, T.measures.c, defaultdict(list)
    for uid, name in conn.execute(sa.select(g.user_id, m.name).select_from(T.member_measures.join(
            T.measures, m.id == g.measure_id)).where(g.workspace_id == ws).order_by(m.title)):
        out[uid].append(name)
    return dict(out)


def for_limited(now: dict) -> dict:
    """What someone who sees only some records gets of a value: not the names of the metrics that it is made of."""
    return {k: now[k] for k in ("value", "objects_used", "left_out", "warning", "groups", "groups_hidden", "columns", "columns_hidden", "cells", "objects") if k in now}


def for_member(conn: Connection, ws: str, user_id: str, view: View, seen: Rows) -> list[dict]:
    """The metrics and rules a limited member was given, over their own objects. How each is defined is left out,
    because a condition can name something they do not see. Someone whom only a label limits was given none: they get those that can be
    worked out from the kinds of records they see."""
    m, g = T.measures.c, T.member_measures.c
    out, shown = [], formats.listed(conn, ws, view)
    given = sa.select(m.definition).where(m.workspace_id == ws) if seen.whole else sa.select(m.definition).select_from(
        T.member_measures.join(T.measures, m.id == g.measure_id)).where(g.workspace_id == ws, g.user_id == user_id)
    for r in conn.execute(given.order_by(m.title)).all():
        d = MeasureDefinition.model_validate(r.definition)
        if d.name in view.measures:
            continue
        about = I.target(conn, ws, d.object_type_id)  # an interface is about several kinds
        if view.closed and (set(about.type_ids) if about else {d.object_type_id}) <= view.closed:  # its title would tell of them
            continue
        item: dict = {"name": d.name, "title": d.title, "kind": d.kind, "percent": d.percent, "severity": d.severity,
                      **{k: v for k, v in d.split().items() if v or k == "group_by"}, "result": None, "problem": None}
        if fmt := formats.of_measure(d, shown):
            item["format"] = fmt
        try:
            _check_references(conn, ws, d, view)
            now = current(conn, ws, d, view, sample=50, seen=seen)
            item["result"] = for_limited(now)
        except ActionError:  # it may count links, or use something hidden from them, since it was given
            if seen.whole:
                continue
            item["problem"] = "This cannot be worked out for you. Ask a workspace owner"
        out.append(item)
    return out


def _slug(text: str) -> str:
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", text).lower()
    return re.sub(r"^[^a-z]+|_+$", "", re.sub(r"[^a-z0-9]+", "_", s))[:60].rstrip("_")


def _words(name: str) -> str:
    return _slug(name).replace("_", " ")


MOVES = {"debit", "debits", "credit", "credits", "withdrawal", "withdrawals", "deposit", "deposits"}


def running(prop: str, properties: Iterable[dict]) -> bool:
    """Whether a column says what was left after each entry, as in a bank statement. Adding these up means nothing."""
    return "balance" in _words(prop).split() and any(MOVES & set(_words(p["name"]).split()) for p in properties)


def suggest(conn: Connection, ws: str, view: View, limit: int = 12) -> list[dict]:
    """Useful starting points read off the ontology. Deterministic, and saved only if a person picks one."""
    have = set(conn.execute(sa.select(T.measures.c.name).where(T.measures.c.workspace_id == ws)).scalars())
    counts = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count()).where(
        T.objects.c.workspace_id == ws, T.objects.c.status == "active", T.objects.c.is_stub.is_(False))
        .group_by(T.objects.c.object_type_id)).all())
    types = G._type_map(conn, ws)
    links = list(G._link_type_map(conn, ws).values())
    ranked = []
    for t in sorted(types.values(), key=lambda t: -counts.get(t["id"], 0)):
        if not counts.get(t["id"]) or t["status"] == "rejected":
            continue
        label = _words(t["name"])
        for p in t["properties"]:
            words = set(_words(p["name"]).split())
            if p["name"] == t["key_property"] or view.hides(t["id"], p["name"]):
                continue
            if p.get("type") in ("integer", "decimal") and words & {"amount", "total", "balance", "value", "outstanding"} and not running(p["name"], t["properties"]):
                ranked.append((0, {"kind": "metric", "title": f"{'' if 'total' in words else 'total '}{_words(p['name'])} of {label}s".capitalize(), "aggregate": "sum",
                                   "property": p["name"]}, t, "It adds up a money or amount column"))
                if when := next((q["name"] for q in t["properties"] if q.get("type") in ("date", "datetime") and not view.hides(t["id"], q["name"])
                                 and "due" not in _words(q["name"]).split()), None):
                    ranked.append((2, {"kind": "metric", "title": f"{_words(p['name'])} of {label}s per month".capitalize(), "aggregate": "sum", "property": p["name"],
                                       "group_by": when, "group_every": "month"}, t, f"It adds the column up for each month of {_words(when)}"))
            elif "due" in words and p.get("type") in ("date", "datetime"):
                ranked.append((1, {"kind": "rule", "title": f"{label.capitalize()}s past their {_words(p['name'])}",
                                   "conditions": [{"property": p["name"], "op": "lt", "days_from_today": 0}]}, t,
                               "It compares a due date with today. Add a condition to leave out settled ones"))
            elif words & {"status", "stage", "category", "city", "region"}:
                ranked.append((2, {"kind": "metric", "title": f"{label.capitalize()}s by {_words(p['name'])}",
                                   "group_by": p["name"]}, t, "It counts objects in each group"))
        for lt in links:
            if lt["source_type_id"] == t["id"] and lt["status"] != "rejected" and lt["target_type_id"] in types:
                other = _words(types[lt["target_type_id"]]["name"])
                ranked.append((1, {"kind": "rule", "title": f"{label.capitalize()}s with no {other}",
                                   "conditions": [{"link_type_id": lt["id"], "op": "is_empty"}]}, t,
                               f"It finds each {label} that is not linked to a {other}"))
    out: list[dict] = []
    for _, body, t, why in sorted(ranked, key=lambda r: r[0]):
        name = _slug(body["title"])
        if name in have or not re.fullmatch(r"[a-z][a-z0-9_]{1,59}", name):
            continue
        have.add(name)
        d = MeasureDefinition(name=name, object_type_id=t["id"], **body)
        out.append({"definition": d.model_dump(mode="json"), "object_type": t["name"], "why": why,
                    "result": evaluate(conn, ws, d, view=view)})
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- answering questions
def _bag(text: str) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", _words(text))} - {
        "", "of", "the", "a", "by", "with", "their", "all", "how", "many", "what", "i", "is", "are", "in", "for", "and"}


def match_question(conn: Connection, ws: str, question: str, view: View, day: date | None = None) -> dict | None:
    """The saved measure whose whole title appears in the question. The most specific one wins."""
    asked = _bag(question)
    best: tuple[int, str] | None = None
    for r in conn.execute(sa.select(T.measures.c.name, T.measures.c.title).where(T.measures.c.workspace_id == ws)
                          .order_by(T.measures.c.name)):
        words = _bag(r.title)
        if r.name not in view.measures and words and words <= asked and (best is None or len(words) > best[0]):
            best = (len(words), r.name)
    return list_measures(conn, ws, view, best[1], sample=50, day=day)[0] if best else None


def _say_periods(m: dict) -> str:
    """The latest periods of a metric that is split by a date."""
    if not m.get("group_every"):
        return ""
    past = m["result"].get("so_far", [])
    said = ", ".join(f"{g['group']}: {_shown(g['value'], m['percent'])}" for g in past)
    return f" By {m['group_every']}: {said}." if past else ""


def say(m: dict) -> str:
    """One plain sentence for a measure's result."""
    r = m["result"]
    if r is None:
        return f"{m['title']} cannot be calculated: {m['problem']}."
    over, terms = r.get("over"), r.get("parts", [])
    if over or terms:
        text = _shown(r["own"] if terms else r["divided"]) + "".join(
            f" {p['role']} {_shown(p['value'])} ({p['title']})" for p in terms)
        text += (", all" if terms else "") + f" divided by {_shown(over['value'])} ({over['title']})" if over else ""
        value = "no value" if r["value"] is None else _shown(r["value"], m["percent"])
        lost = sum(v for x in (r, over or {"left_out": {}}, *terms) for k, v in x["left_out"].items() if k != "referenced_only")
        return (f"{m['title']}: {value}, which is {text}." + _say_periods(m)
                + (f" {lost} were left out because their value is missing or not a number." if lost else "")
                + (f" {r['warning']}." if r["warning"] else ""))
    skipped = sum(v for k, v in r["left_out"].items() if k != "referenced_only")
    if m["kind"] == "rule":
        text = f"{m['title']}: {r['value']} {m['object_type']} object(s) need attention."
    elif r["value"] is None:
        text = f"{m['title']}: no {m['object_type']} object has a usable value."
    else:
        text = f"{m['title']}: {_shown(r['value'])}, from {r['objects_used']} {m['object_type']} object(s)"
        text += f", each {m['property']} times {m['times']}." if m.get("times") else "."
    text += _say_periods(m)
    if skipped:
        text += f" {skipped} were left out because their value is missing or not a {'date' if 'not_a_date' in r['left_out'] else 'number'}."
    return text + (f" {r['warning']}." if r["warning"] else "")


# --------------------------------------------------------------------------- showing objects
def _known(about: I.Target) -> set[str]:
    """What can be shown. Not a name that a formula and a new column share: it would show another value than was meant."""
    return {p["name"] for p in about.properties} - (about.calculated.problems.keys() if about.calculated else set())


def _order(v: Any) -> tuple:
    """Numbers before texts. Empty for an object without a value."""
    if v in (None, ""):
        return ()
    v = lists.text(v)
    n = _number(v)
    return (0, n, "") if n is not None else (1, 0, str(v).casefold())
