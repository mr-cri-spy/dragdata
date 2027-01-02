"""Values added up over linked records, such as ``total(Invoice, amount - paid, due < today())`` on a customer.

``formulas`` reads the text. This module says which records a name stands for, and works the values out for many
objects at once, now or as they were known on a past day. Nothing is stored. A linked record counts once, however many
files link it. If a record that counts has no usable value, the result is empty: a total that silently leaves something
out would look complete.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, DecimalException
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import series

if TYPE_CHECKING:
    from .formulas import Calculated, Expr
    from .past import Past
    from .this_record import Asked, Company

FAR = 2  # links that a formula can reach over, one after the other
FUNCTIONS = {
    "count": ("count(Linked, condition)", "How many linked records there are. The condition can be left out"),
    "total": ("total(Linked, value, condition)", "A value of each linked record, added up. The condition can be left out"),
    "average": ("average(Linked, value, condition)", "The average over linked records"),
    "smallest": ("smallest(Linked, value, condition)", "The smallest number or earliest date among linked records"),
    "list": ("list(Linked, value, condition)", "A value of each linked record as a list, for a function in code. The condition can be left out"),
    "largest": ("largest(Linked, value, condition)", "The biggest number or latest date among linked records"),
    "value_of": ("value_of(Linked, value, condition)", "The value of the linked record, such as the region of the customer of an invoice. Empty if several say different things"),
    "different": ("different(Linked, value, condition)", "How many different values linked records have"),
    "values_of": ("values_of(Linked, value, condition)", "The different values of linked records as one text, such as Pune; Surat"),
    "latest": ("latest(Linked, date, value, condition)", "The value of the linked record with the latest date or time, such as the last reading"),
    "earliest": ("earliest(Linked, date, value, condition)", "The same for the earliest date or time"),
    "series": ("series(Linked, date, value, condition)", "The numbers of linked records over time, as a line on the page of the record"),
}
LATER = (*series.TIMED, "value_of", "different", "values_of")  # words that a workspace may have used for a function of its own before
MAX_NAMED = 20  # different values that one text tells
PLAIN = re.compile(r"[A-Za-z_]\w*")


@dataclass(frozen=True)
class End:
    """The records at the other end of one link type."""
    link_type_id: str
    link: str      # its name
    own: str       # the end this type is at: "source" or "target"
    type_id: str   # what is at the other end
    type_name: str


@dataclass(frozen=True)
class Way(End):
    calculated: Calculated = field(repr=False)  # the properties and formulas of the linked type


@dataclass(frozen=True)
class Linked:
    """One value to work out over linked records."""
    key: str  # what it is called among an object's values; no property can have this name
    how: str
    way: Way
    value: Expr | None
    only: Expr | None
    names: frozenset[str]  # the properties and formulas of the linked type that it reads
    at: Expr | str | None = None  # when, for a value over time: a stored property, which can hold a time of day, or a date worked out

    @property
    def none(self) -> Decimal | tuple | None:
        """The result where nothing is linked."""
        return () if self.how == "list" else Decimal(0) if self.how in ("count", "total", "different") else None

    def told_by(self, props: dict) -> bool:
        """Whether a record that is only referred to already tells this: a salary sheet names the employee, whose own file never came."""
        return self.how == "value_of" and self.only is None and len(self.names) == 1 and all(props.get(n) not in (None, "") for n in self.names)

    @property
    def pairs(self) -> set[tuple[str, str]]:
        """The (type, stored property) pairs behind it, also those of records one link further."""
        return self.near | {p for n in self.names for p in self.way.calculated.pairs(n)}

    @property
    def near(self) -> set[tuple[str, str]]:
        """The same for the linked records alone."""
        return {(self.way.type_id, p) for n in self.names for p in self.way.calculated.behind(n)}

    @property
    def follows(self) -> set[str]:
        """The link types that it goes over itself."""
        return {self.way.link_type_id}

    def by_type(self) -> Iterator[tuple[str, str, set[str]]]:
        """The types it reads itself, with their properties."""
        yield self.way.type_id, self.way.type_name, {p for _, p in self.near}

    def reach(self) -> Iterator[Linked | Asked]:
        """This, and what the formulas it adds up read over a link of their own."""
        yield self
        for s in self.way.calculated.linked_of(sorted(self.names)).values():
            yield from s.reach()


def ends(types: dict[str, dict], links: Iterable[dict], type_id: str) -> list[End]:
    """What a type is linked to. Links between records of the same type are left out: their two ends mean different things."""
    out = []
    for lt in links:
        a, b = lt["source_type_id"], lt["target_type_id"]
        if lt["status"] == "rejected" or a == b or type_id not in (a, b):
            continue
        other = types.get(b if a == type_id else a)
        if other and other["status"] != "rejected":
            out.append(End(lt["id"], lt["name"], "source" if a == type_id else "target", other["id"], other["name"]))
    return sorted(out, key=lambda e: (e.type_name.casefold(), e.link))


def find(all_ends: list[End], word: str) -> End | str:
    """The end that ``word`` stands for, a type or a link type, or why there is none."""
    w = word.casefold()
    for hits in ([e for e in all_ends if e.type_name.casefold() == w], [e for e in all_ends if e.link.casefold() == w]):
        if len(hits) == 1:
            return hits[0]
        if hits:
            return f"There are several links to {hits[0].type_name}. Name the link instead: {', '.join(e.link for e in hits)}" \
                if len({e.type_id for e in hits}) == 1 else f"Several links are called {word}. Name the linked type instead"
    return f"There are no linked records called {word!r}" + (
        f". You can use {', '.join(u['use'] for u in names(all_ends))}" if all_ends else ", as this type has no links")


def written(name: str) -> str:
    """A name as it is put in a formula."""
    return name if PLAIN.fullmatch(name) else f"[{name}]" if "]" not in name else f'"{name}"'


def names(all_ends: list[End]) -> list[dict]:
    """How a formula names each kind of linked record."""
    out = []
    for e in all_ends:
        use = next((n for n in (e.type_name, e.link) if find(all_ends, n) == e), None)
        if use:
            out.append({"use": written(use), "type_id": e.type_id, "type": e.type_name, "link": e.link})
    return out


class Values:
    """What was worked out, by object."""

    def __init__(self, specs: dict[str, Linked | Asked]):
        self.specs = specs
        self.found: dict[str, dict[str, tuple[int, Any]]] = {k: {} for k in specs}
        self.companies: dict[str, Company] = {}  # for each function in code that gets the record itself

    def of(self, object_id: str) -> dict[str, Any]:
        return {k: self.companies[k].answer(object_id) if k in self.companies else self.found[k][object_id][1] if object_id in self.found[k] else s.none
                for k, s in self.specs.items()}

    def records(self, object_id: str, key: str) -> int:
        """How many linked records met the condition."""
        return self.found[key].get(object_id, (0, None))[0]


def load(conn: Connection, ws: str, made: Calculated, wanted: Iterable[str], today: date,
         ids: Collection[str] | None = None, past: tuple[Past, date] | None = None) -> Values:
    """Everything the formulas ``wanted`` need from linked records, for the objects ``ids`` or for all of them.

    With ``past``, the records and links are those known at the end of that day."""
    out = Values(made.linked_of(wanted))
    groups: dict[tuple[str, str], list[Linked]] = defaultdict(list)
    for s in out.specs.values():
        if isinstance(s, Linked):
            groups[s.way.link_type_id, s.way.own].append(s)
            continue
        from .this_record import Company  # it builds on this module
        out.companies[s.key] = Company(conn, ws, s, ids, past)
    for specs in groups.values():
        way = specs[0].way
        if ids is None and past is None and _at_once(conn, ws, way, specs, today, out):
            continue
        owners: dict[str, set[str]] = defaultdict(set)
        for a, b in _pairs(conn, ws, way, ids, past):
            owners[b].add(a)
        tallies: list[dict[str, list]] = [defaultdict(list) for _ in specs]
        reads = {n for s in specs for n in s.names}
        further = load(conn, ws, way.calculated, reads, today, None if ids is None else owners.keys(), past)  # how far is limited where they are read
        found = _records(conn, ws, way, owners, ids, past)
        if any(s.how == "list" for s in specs):  # always in the same order, and in the same one for every list of these records
            found = iter(sorted(found, key=lambda r: r[0]))
        for oid, stored, stub in found:
            props = None if stub else stored
            get = way.calculated.reader(props or {}, reads, today, dict.fromkeys(further.specs) if props is None else further.of(oid))
            for s, tally in zip(specs, tallies):
                if stub and s.value is not None and s.told_by(stored):
                    value = _run(s.value, way.calculated.reader(stored, reads, today, dict.fromkeys(further.specs)), today)
                    for owner in owners[oid]:
                        tally[owner].append(value)
                    continue
                counts = True if s.only is None else _run(s.only, get, today)
                if counts is False:
                    continue
                value = None if counts is None else Decimal(1) if s.value is None else _run(s.value, get, today)
                if s.at is not None:  # one that may not count at all has no place in time, so it is told or makes the end unknown
                    at = (props or {}).get(s.at) if isinstance(s.at, str) else _run(s.at, get, today)
                    value = (None if counts is None else series.moment(at), value)
                if s.how == "list" and counts:  # a blank in a list is seen by the function that gets it
                    value = (value,)
                for owner in owners[oid]:
                    tally[owner].append(value)
        for s, tally in zip(specs, tallies):
            out.found[s.key] = {owner: (len(v), _together(s.how, v)) for owner, v in tally.items()}
    return out


def _at_once(conn: Connection, ws: str, way: Way, specs: list[Linked], today: date, out: Values) -> bool:
    """The same for all objects, with linked records that are alike read once. False if each has to be looked at on its own:
    their order counts, or they are worked out from records one link further."""
    reads = {n for s in specs for n in s.names}
    if any(s.how == "list" or s.at is not None for s in specs) or way.calculated.linked_of(reads):
        return False
    from . import by_value  # it builds on this module
    found = by_value.reached(conn, ws, way.link_type_id, way.own, way.type_id, {p for n in reads for p in way.calculated.behind(n)})
    if found is None:
        return False
    tallies: list[dict[str, list]] = [defaultdict(list) for _ in specs]
    known: dict[tuple, list[tuple[bool, Any]]] = {}  # for each value to work out, whether such a record counts, and what it gives
    for owner, n, key, stored, stub in found:
        if (each := known.get(key)) is None:
            nothing, told = way.calculated.reader({}, reads, today), way.calculated.reader(stored, reads, today)
            each = known[key] = []
            for s in specs:
                get = told if not stub or s.told_by(stored) else nothing
                counts = True if s.only is None else _run(s.only, get, today)
                each.append((counts is not False, None if counts is None or counts is False else Decimal(1) if s.value is None else _run(s.value, get, today)))
        for (counted, value), tally in zip(each, tallies):
            if counted:
                tally[owner].extend([value] * n)
    for s, tally in zip(specs, tallies):
        out.found[s.key] = {owner: (len(v), _together(s.how, v)) for owner, v in tally.items()}
    return True


def read_for(made: Calculated, wanted: Iterable[str]) -> Iterator[End]:
    """The links that ``load`` follows for all objects. It reads each of these links, and the records they lead to."""
    groups: dict[tuple[str, str], list[Linked]] = defaultdict(list)
    for s in made.linked_of(wanted).values():
        if isinstance(s, Linked):
            groups[s.way.link_type_id, s.way.own].append(s)
        else:
            yield from s.ways
    for specs in groups.values():
        yield specs[0].way
        yield from read_for(specs[0].way.calculated, {n for s in specs for n in s.names})


def _run(e: Expr, get: Callable[[str], Any], today: date) -> Any:
    try:
        return e.run((get, today))
    except (DecimalException, OverflowError):
        return None


def _together(how: str, values: list) -> Any:
    from .formulas import sized  # it builds on this module
    if how in series.TIMED:
        return series.line(values) if how == "series" else series.at_end(how, values)
    if any(v is None for v in values):
        return None
    if how == "list":
        return tuple(v for v, in values)
    if how == "value_of":
        return values[0] if all(v == values[0] for v in values) else None
    if how in ("different", "values_of"):
        return _different(values, how == "values_of")
    if how in ("smallest", "largest"):
        return min(values) if how == "smallest" else max(values)
    total = sized(sum(values, Decimal(0)))
    return total / len(values) if how == "average" and total is not None else total


def _different(values: list, named: bool) -> Decimal | str:
    """How many different values there are, or their text. Capitals make no difference, as when texts are compared."""
    from .formulas import say  # it builds on this module
    found: dict[Any, Any] = {}
    for v in sorted(values, key=lambda v: (str(v).casefold(), str(v)) if isinstance(v, str) else (v, "")):
        found.setdefault(v.casefold() if isinstance(v, str) else v, v)
    if not named:
        return Decimal(len(found))
    said = [say(v) for v in found.values()]
    return "; ".join(said[:MAX_NAMED]) + (f"; and {len(said) - MAX_NAMED} more" if len(said) > MAX_NAMED else "")


def _parts(ids: Iterable[str]) -> Iterator[list[str]]:
    listed = sorted(ids)
    for i in range(0, len(listed), 500):
        yield listed[i:i + 500]


def _pairs(conn: Connection, ws: str, way: End, ids: Collection[str] | None, past: tuple[Past, date] | None
           ) -> Iterator[tuple[str, str]]:
    """Each object with a record it is linked to."""
    if past:
        from .past import end_of
        for a, b in past[0].pairs(end_of(past[1]), way.link_type_id):
            own, other = (a, b) if way.own == "source" else (b, a)
            if ids is None or own in ids:
                yield own, other
        return
    k = T.links.c
    own_end, other_end = (k.source_id, k.target_id) if way.own == "source" else (k.target_id, k.source_id)
    q = sa.select(own_end, other_end).where(k.workspace_id == ws, k.link_type_id == way.link_type_id, k.status == "active")
    for some in [None] if ids is None else _parts(ids):
        for a, b in conn.execute(q if some is None else q.where(own_end.in_(some))):
            yield a, b


def _records(conn: Connection, ws: str, way: Way, wanted: Collection[str], ids: Collection[str] | None,
             past: tuple[Past, date] | None) -> Iterator[tuple[str, dict, bool]]:
    """The linked records with their values, and whether one was only referred to: then only what was said there is known about it."""
    if past:
        from .past import end_of
        for oid in wanted:
            if state := past[0].state(oid, end_of(past[1])):
                yield oid, state.properties or {}, bool(state.is_stub)
        return
    o = T.objects.c
    q = sa.select(o.id, o.properties, o.is_stub).where(o.workspace_id == ws, o.status == "active")
    if ids is None and len(wanted) > 500:
        for r in conn.execute(q.where(o.object_type_id == way.type_id)):
            if r.id in wanted:
                yield r.id, r.properties or {}, bool(r.is_stub)
        return
    for some in _parts(wanted):
        for r in conn.execute(q.where(o.id.in_(some))):
            yield r.id, r.properties or {}, bool(r.is_stub)
