"""A formula that hands its whole record to a function in code, as in ``owes(this)`` or ``late_fee(this, 30)``.

The function reads the record, follows its links and searches, which a formula cannot do itself. A formula is worked out
for many records in one go, and a question to the database for each of them would take minutes. So whatever the function
asks for one record is read for all of them at once, and kept until the page is answered.

Which properties it can read is worked out from the code before it runs. That is what decides who may see the result, so
a run that reads anything else is stopped.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import code_functions as CF
from . import db as T
from . import formulas as F
from . import linked as L
from . import lists
from . import small_python as P
from .by_function import World, _one
from .profiling import normalize_key
from .small_python import CodeError, Record
from .visibility import EVERYTHING, current_names

if TYPE_CHECKING:
    from .past import Past

MAX_HELD = 200_000  # records that are read for all the records of one answer together
MANY = 1_000
FEW = 20  # for so few records a search asks the database, instead of reading every record of the type
WORD = "this"


@dataclass(frozen=True)
class Asked:
    """What a formula needs to call one function on its record. It stands beside ``linked.Linked``, and is loaded with it."""
    key: str
    f: P.Function
    others: dict[str, P.Function] = field(repr=False)
    meter: P.Meter = field(repr=False)
    pairs: frozenset[tuple[str, str]]  # every (type, stored property) that the code can read
    types: dict[str, str]  # each type whose records it can reach, with its name. Its own is the first
    ways: tuple[L.End, ...]  # each link that it can follow

    none = None  # only a record that was loaded has an answer

    @property
    def follows(self) -> set[str]:
        return {w.link_type_id for w in self.ways}

    @property
    def near(self) -> set[tuple[str, str]]:
        return set(self.pairs)

    def by_type(self) -> Iterator[tuple[str, str, set[str]]]:
        """The types of the other records it reads, with the properties."""
        for i, (tid, name) in enumerate(self.types.items()):
            props = {p for t, p in self.pairs if t == tid}
            if i or any(w.type_id == tid for w in self.ways):
                yield tid, name, props

    def reach(self) -> Iterator[Asked]:
        yield self


def reach(f: P.Function, others: dict[str, P.Function], meter: P.Meter, types: dict[str, dict], links: list[dict], type_id: str) -> Asked:
    """All that ``f`` can read when it starts at a record of ``type_id``, or a ``FormulaError`` if a name in it leads nowhere.

    It follows every link that the code names from every type it can get to, so it finds too much rather than too little."""
    if f.elsewhere:  # a list would ask it for every record, and a past day would get the answer of today
        raise F.FormulaError(f"{f.name} asks {f.elsewhere}, which a formula cannot do. Ask it on the page of the record, or use it in an action")
    if f.gives == P.CHANGES or f.gives.endswith(P.RECORD):
        raise F.FormulaError(f"{f.name} gives {'' if f.gives == P.CHANGES else 'a '}{f.gives}, and a formula needs a value")
    there = {t["id"]: t for t in types.values() if t["status"] != "rejected"}
    named = {t["name"].casefold(): t["id"] for t in there.values()}
    found: dict[str, str] = {type_id: there[type_id]["name"]}
    for word, _, _ in f.names:
        if word and word.casefold() not in named:
            raise F.FormulaError(f"{f.name}: there is no type of record called {word}")
        if word:
            tid = named[word.casefold()]
            found[tid] = there[tid]["name"]
    ways: dict[tuple[str, str], L.End] = {}
    new, met = list(found), set[str]()
    while new:
        ends = L.ends(types, links, new.pop())
        for word in sorted(f.links):
            if isinstance(e := L.find(ends, word), L.End):
                met.add(word)
                ways[e.link_type_id, e.own] = e
                if e.type_id not in found:
                    found[e.type_id] = e.type_name
                    new.append(e.type_id)
    if left := sorted(f.links - met):
        raise F.FormulaError(f"{f.name}: there are no linked records called {left[0]!r}")
    words = f.words | {p for _, props, _ in f.names for p in props}
    pairs = {(tid, have.get(p, p)) for tid in found for have in [current_names(there[tid]["properties"])] for p in words}
    stored = {(tid, p["name"]) for tid in found for p in there[tid]["properties"]}
    return Asked(f"\0{WORD}:{f.name}", f, others, meter, frozenset(pairs & stored), found, tuple(ways.values()))


class Company(World):
    """The records that are worked out together. What one of them needs is read for all."""

    def __init__(self, conn: Connection, ws: str, asked: Asked, ids: Collection[str] | None, past: tuple[Past, date] | None):
        super().__init__(conn, ws, EVERYTHING)  # who may see the result was decided from what the code can read
        self.asked_for, self.past, self.why = asked, past, ""
        self.own = next(iter(asked.types))
        self.few = ids is not None and len(ids) <= FEW
        # The records that were met together. None stands for every record of a type.
        self.groups: list[Collection[str] | None] = [None if ids is None else frozenset(ids)]
        self.group: dict[str, int] = {}
        self.near: dict[tuple[int, str, str], dict[str, list[str]]] = {}
        self.whole: dict[str, list[str]] = {}
        self.places: dict[tuple[str, str], dict[Any, list[str]]] = {}
        self.started = False

    # ----------------------------------------------------------------- the records
    def _keep(self, rows: Iterable[Any], group: int) -> list[str]:
        out = []
        for r in rows:
            out.append(r.id)
            if r.id not in self.rows:
                self.rows[r.id] = r
                self.group[r.id] = group
        if len(self.rows) > MAX_HELD:
            raise P.TooMuch(f"{self.asked_for.f.name} reads more than {MAX_HELD:,} records for this answer. Ask about fewer", 409)
        return out

    def _of(self, ids: Collection[str], type_id: str) -> Iterator[Any]:
        """These records, all of one type."""
        if self.past:
            from .past import end_of
            for i in ids:
                if s := self.past[0].state(i, end_of(self.past[1])):
                    yield s
            return
        o = T.objects.c
        if len(ids) > MANY:  # reading the whole type once is then quicker than asking for them in parts
            yield from (r for r in self.conn.execute(self._rows().where(o.object_type_id == type_id)) if r.id in ids)
            return
        for some in L._parts(ids):
            yield from self.conn.execute(self._rows().where(o.id.in_(some)))

    def _rows(self) -> sa.Select:
        o = T.objects.c
        return sa.select(o.id, o.object_type_id, o.title, o.key_value, o.properties).where(o.workspace_id == self.ws, o.status == "active")

    def _all_of(self, type_id: str) -> list[str]:
        if type_id not in self.whole:
            if self.past:
                from .past import end_of
                rows: Iterable[Any] = self.past[0].every(type_id, end_of(self.past[1]))
            else:
                o, q = T.objects.c, self._rows()
                many = self.conn.execute(sa.select(sa.func.count()).select_from(q.where(o.object_type_id == type_id).limit(MAX_HELD + 1).subquery())).scalar_one()
                if many > MAX_HELD:
                    raise P.TooMuch(f"There are more than {MAX_HELD:,} {self.types[type_id]['name']} for {self.asked_for.f.name} to go through", 409)
                rows = self.conn.execute(q.where(o.object_type_id == type_id))
            self.groups.append(None)
            self.whole[type_id] = self._keep(rows, len(self.groups) - 1)
        return self.whole[type_id]

    def start(self, object_id: str) -> Record | None:
        if not self.started:
            self.started = True
            first = self.groups[0]
            if first is None:
                self._all_of(self.own)
            else:
                self._keep(self._of(first, self.own), 0)
        r = self.rows.get(object_id)
        return Record(r.id, r.object_type_id, r.title) if r else None

    # ----------------------------------------------------------------- what the function asks
    def read(self, record: Record, name: str) -> Any:
        return self._stored(record, self._told(record.type_id, name))

    def _told(self, type_id: str, name: str) -> dict:
        """The property, if the code alone tells that it is read."""
        p = self.property_of(type_id, name)
        if (type_id, p["name"]) not in self.asked_for.pairs:
            raise CodeError(f"In a formula the code has to name {p['name']} itself, as in record[\"{p['name']}\"]")
        return p

    def linked(self, record: Record, word: str) -> list[Record]:
        end = L.find(L.ends(self.types, self.links, record.type_id), word)
        if isinstance(end, str):
            raise CodeError(f"{self.types[record.type_id]['name']}: {end}")
        at = (self.group[record.id], end.link_type_id, end.own)
        if at not in self.near:
            self.near[at] = self._follow(self.groups[at[0]], end)
        found = self.near[at].get(record.id, [])
        if len(found) > P.MAX_LIST:
            raise CodeError(f"{record.title} is linked to more than {P.MAX_LIST:,} {word}. A list can have {P.MAX_LIST:,} values")
        return self._records(found)

    def _follow(self, ids: Collection[str] | None, end: L.End) -> dict[str, list[str]]:
        others: dict[str, set[str]] = defaultdict(set)
        for own, other in L._pairs(self.conn, self.ws, end, ids, self.past):
            others[own].add(other)
        every = frozenset(i for found in others.values() for i in found)
        self.groups.append(every)
        self._keep(self._of(every - self.rows.keys(), end.type_id), len(self.groups) - 1)
        return {own: sorted((i for i in found if i in self.rows), key=self._place) for own, found in others.items()}

    def _place(self, object_id: str) -> tuple[str, str]:
        r = self.rows[object_id]
        return r.key_value, r.id

    def _records(self, ids: Iterable[str]) -> list[Record]:
        return [Record(r.id, r.object_type_id, r.title) for r in (self.rows[i] for i in ids)]

    def find(self, type_name: str, values: dict[str, Any]) -> list[Record]:
        t = self.type_named(type_name)
        want = [(self._told(t["id"], name), v) for name, v in values.items()]
        if self.few and not self.past:
            return super().find(type_name, values)
        for p, v in want:
            self._fits(t, _one(p), v)
        want.sort(key=lambda x: x[0]["name"] != t["key_property"])  # the key leaves the fewest
        if not want:
            found = self._all_of(t["id"])
        else:
            (p, v), more = want[0], want[1:]
            held = self._by_value(t, p)
            found = [i for i in held.get(normalize_key(CF.plain(v)) if p["name"] == t["key_property"] else v, []) if all(
                w in self._values(t, q, i) for q, w in more)]
        if len(found) > P.MAX_LIST:
            raise CodeError(f"find gives more than {P.MAX_LIST:,} {t['name']}. Say more about which ones are meant")
        return self._records(sorted(found, key=self._place))

    def _met(self, rows: list[Any]) -> list[Record]:
        """What the search of ``World`` found, for a few records."""
        self.groups.append(frozenset(r.id for r in rows))
        return self._records(self._keep(rows, len(self.groups) - 1))

    def _values(self, t: dict, p: dict, object_id: str) -> list[Any]:
        r = self.rows[object_id]
        if p["name"] == t["key_property"]:
            return [r.key_value]
        return [F._typed(F.kind_of(_one(p)), x) for x in lists.each((r.properties or {}).get(p["name"]))]

    def _by_value(self, t: dict, p: dict) -> dict[Any, list[str]]:
        at = (t["id"], p["name"])
        if at not in self.places:
            places: dict[Any, list[str]] = defaultdict(list)
            for i in self._all_of(t["id"]):
                for v in dict.fromkeys(self._values(t, p, i)):
                    places[v].append(i)
            self.places[at] = places
        return self.places[at]

    # ----------------------------------------------------------------- one answer
    def answer(self, object_id: str) -> Callable[[list[Any], date], Any]:
        def ask(values: list[Any], today: date) -> Any:
            a = self.asked_for
            if (record := self.start(object_id)) is None:
                return None
            try:
                out = a.f.call_on(self, [record if v is WORD else v for v in values], today, a.others, a.meter)
            except CodeError as exc:  # as with a division by zero in a formula, it is not known
                self.why = self.why or str(exc)
                return None
            return None if out == "" else out
        return ask

    def seen(self, object_id: str) -> list[dict]:
        """How many records of each type were read for ``object_id``, when it was alone."""
        n: dict[str, int] = defaultdict(int)
        for i, r in self.rows.items():
            n[r.object_type_id] += i != object_id
        return [{"type": self.types[tid]["name"], "records": k} for tid, k in n.items() if k]
