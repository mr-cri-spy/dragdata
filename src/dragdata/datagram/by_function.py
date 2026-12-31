"""Actions whose changes are all worked out by a function in code: which records to change, create, link or delete.
A lookup of an action can also take its one value from such a function, which then only reads.

The function reads records through a :class:`World`, which only notes what it wants to change. What comes out is a plan,
a plain list that is shown before anything happens, approved, worked out again when it is applied, and refused if it is
not the same by then. The edits themselves, with their undo, are those of every other action.

A function reads as a viewer who holds no security label. Its answer is written where others see it, so it may not come
from something that is hidden from anyone.
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextlib import nullcontext
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import actions as AX
from . import code_functions as CF
from . import creation
from . import db as T
from . import formulas as F
from . import graphops as G
from . import link_limits
from . import linked as L
from . import lists
from . import lookups as LU
from . import ask_model, labels, looking, outside
from . import small_python as P
from .actions import ActionDefinition, ActionError, CodeEdit, CreateEdit, LinkedError, Lookup
from .pipeline import jsonable
from .profiling import normalize_key
from .renames import FIXED
from .small_python import CodeError, Record
from .visibility import View, current_names

MOVED = "Someone else was changing the same records at that moment. Try again"
MAX_CHANGES = 200  # records and links together, so a person can still read the list
MAX_READ = 2_000  # records in one run. They are locked while it is applied
MAX_SEARCHED = 20_000  # records of one type that ``find`` goes through
MAX_THROUGH = 100_000  # records that all searches and links of one run go through together
MAX_ASKED = 400  # questions to the database in one run
CODE = "code:"  # what the plan is called among the values that were worked out


class Hidden(CodeError):
    """The function reads a property that the reader may not see."""


def _one(p: dict) -> dict:
    """One value of a property that holds a list. Any other one as it is."""
    return {**p, "type": kind} if (kind := lists.element(p.get("type"))) else p


class World:
    """What one run of a function sees and wants to change. Nothing is written here."""

    def __init__(self, conn: Connection, ws: str, view: View | None = None, whose: str = "some members", said: dict[str, bytes] | None = None):
        """``view`` is what the reader may see, and ``whose`` names them. Without it, what every member may. ``said`` is what other
        systems answered in a run before this one."""
        self.outside = outside.Asker(conn, ws, said)
        self.model = ask_model.Asker(conn, ws, self.outside.said)
        self.conn, self.ws, self.view, self.whose = conn, ws, View.load(conn, ws) if view is None else view, whose
        self.types = {i: t for i, t in G._type_map(conn, ws).items() if t["status"] != "rejected"}
        self.links = [lt for lt in G._link_type_map(conn, ws).values() if lt["status"] != "rejected"]
        self.rows: dict[str, Any] = {}  # the stored records it has met
        self.behind: set[tuple[str, str]] = set()  # every [type, property] it has read or set
        self.values: dict[str, dict[str, Any]] = {}  # what it sets, by record
        self.made: dict[str, tuple[str, Any]] = {}  # the type and the key of each new record
        self.joined: dict[tuple[str, str, str], None] = {}
        self.cut: dict[str, tuple[dict, str, str]] = {}
        self.gone: dict[str, None] = {}
        self.followed: set[tuple[str, str, str]] = set()  # the links it went over: the type of link, which end was known, and that record
        self.asked = self.through = 0
        self.sources: set[str | None] = set()  # the types that something it was told comes from, beside ``rows``. None: some type

    # ----------------------------------------------------------------- names
    def type_named(self, word: str) -> dict:
        hits = [t for t in self.types.values() if t["name"].casefold() == word.casefold()]
        if len(hits) != 1:
            raise CodeError(f"There is no type of record called {word}" if not hits else f"Several types are called {word}")
        return hits[0]

    def property_of(self, type_id: str, name: str) -> dict:
        """The property, also under a name that it had before."""
        t = self.types[type_id]
        have = {p["name"]: p for p in t["properties"]}
        p = have.get(name) or have.get(current_names(t["properties"]).get(name, ""))
        if p is None:
            near = next((n for n in have if n.replace("_", "").casefold() == name.replace("_", "").casefold()), None)
            raise CodeError(f"{t['name']} has no property {name}" + (f". It has {near}" if near else ""))
        if self.view.hides(type_id, p["name"]):
            raise Hidden(f"{p['name']} of {t['name']} is hidden from {self.whose}, so a function cannot use it")
        return p

    def property_of_any(self, name: str) -> None:
        if not any(name in {p["name"] for p in t["properties"]} or name in current_names(t["properties"]) for t in self.types.values()):
            raise CodeError(f"No type of record has a property {name}")

    def _question(self) -> None:
        self.asked += 1
        if self.asked > MAX_ASKED:
            raise CodeError(f"The function asks for records more than {MAX_ASKED} times. Follow a link once and keep what it gives")

    def _went(self, n: int) -> None:
        self.through += n
        if self.through > MAX_THROUGH:
            raise CodeError(f"The function goes through more than {MAX_THROUGH:,} records. Search once, before the loop, and keep what it gives")

    def _met(self, rows: list[Any]) -> list[Record]:
        self.rows |= {r.id: r for r in rows}
        if len(self.rows) > MAX_READ:
            raise CodeError(f"The function reads more than {MAX_READ:,} records")
        return [Record(r.id, r.object_type_id, r.title) for r in rows]

    # ----------------------------------------------------------------- reading
    def record(self, object_id: str) -> Record:
        o = T.objects.c
        row = self.conn.execute(sa.select(T.objects).where(o.workspace_id == self.ws, o.id == object_id, o.status == "active")).first()
        if row is None:
            raise ActionError("A record that was chosen is not there any more", 404)
        return self._met([row])[0]

    def read(self, record: Record, name: str) -> Any:
        p = self.property_of(record.type_id, name)
        self.behind.add((record.type_id, p["name"]))
        if p["name"] in (mine := self.values.get(record.id, {})):
            return mine[p["name"]]
        if record.id in self.made:
            return None
        return self._stored(record, p)

    def _stored(self, record: Record, p: dict) -> Any:
        v = (self.rows[record.id].properties or {}).get(p["name"])
        out = F._typed(F.kind_of(p), v)
        if out is None and v not in (None, ""):
            raise CodeError(f"{p['name']} of {record.title} is said to be a {F.kind_of(p)}, and it holds something else")
        return out

    def linked(self, record: Record, word: str) -> list[Record]:
        end = L.find(L.ends(self.types, self.links, record.type_id), word)
        if isinstance(end, str):
            raise CodeError(f"{self.types[record.type_id]['name']}: {end}")
        if record.id in self.made:
            return []
        self._question()
        o = T.objects.c
        rows = self.conn.execute(sa.select(T.objects).where(o.workspace_id == self.ws, o.status == "active", self._over(end, record)).order_by(
            o.key_value, o.id).limit(P.MAX_LIST + 1)).all()
        if len(rows) > P.MAX_LIST:
            raise CodeError(f"{record.title} is linked to more than {P.MAX_LIST:,} {word}. A list can have {P.MAX_LIST:,} values")
        self._went(len(rows))
        return self._met(list(rows))

    def _over(self, end: L.End, record: Record) -> Any:
        """The condition for the records at the other end of these links."""
        self.followed.add((end.link_type_id, end.own, record.id))
        self.sources.add(end.type_id)  # that there is none tells something too
        k = T.links.c
        mine, other = (k.source_id, k.target_id) if end.own == "source" else (k.target_id, k.source_id)
        return T.objects.c.id.in_(sa.select(other).where(
            k.workspace_id == self.ws, k.link_type_id == end.link_type_id, k.status == "active", mine == record.id))

    def _alike(self, t: dict, p: dict, v: Any) -> Any:
        """The condition for this value, or None where the database cannot tell."""
        if p["name"] == t["key_property"]:
            return T.objects.c.key_value == normalize_key(CF.plain(v))
        if F.kind_of(p) == F.TEXT and not lists.element(p.get("type")):
            return sa.cast(T.objects.c.properties[p["name"]].as_string(), sa.Text) == v
        return None

    def search(self, type_id: str, equal: list[tuple[dict, Any]], holds: Callable[[Any], bool], order: Callable[[Any], Any] | None, down: bool, most: int,
               near: tuple[L.End, Record] | None = None) -> tuple[int, list[Record]] | None:
        """The first ``most`` records of a type for which ``holds`` is true, and how many there are, or None when there are too many to go
        through. ``order`` gives what they are sorted by, with the blank ones last. Only those that come back count as read."""
        t, o = self.types[type_id], T.objects.c
        self.sources.add(type_id)
        where = [o.workspace_id == self.ws, o.status == "active", o.object_type_id == type_id, *([self._over(*near)] if near else [])]
        where += [c for p, v in equal if (c := self._alike(t, p, v)) is not None]
        found: list[tuple[Any, str]] = []
        for n, r in enumerate(self.conn.execute(sa.select(T.objects).where(*where).order_by(o.key_value, o.id).limit(MAX_SEARCHED + 1))):
            if n == MAX_SEARCHED:
                return None
            if holds(r):
                found.append((order(r) if order else None, r.id))
        known = sorted((f for f in found if f[0] is not None), key=lambda f: f[0], reverse=down)
        ids = [i for _, i in [*known, *(f for f in found if f[0] is None)][:most]]
        rows = {r.id: r for r in self.conn.execute(sa.select(T.objects).where(o.id.in_(ids)))} if ids else {}
        return len(found), self._met([rows[i] for i in ids if i in rows])

    def find(self, type_name: str, values: dict[str, Any]) -> list[Record]:
        t, o = self.type_named(type_name), T.objects.c
        self.sources.add(t["id"])
        want = [(self.property_of(t["id"], name), v) for name, v in values.items()]
        for p, v in want:
            self._fits(t, _one(p), v)
            self.behind.add((t["id"], p["name"]))
        self._question()
        where = [o.workspace_id == self.ws, o.status == "active", o.object_type_id == t["id"]]
        where += [c for p, v in want if (c := self._alike(t, p, v)) is not None]
        many = self.conn.execute(sa.select(sa.func.count()).select_from(sa.select(o.id).where(*where).limit(MAX_SEARCHED + 1).subquery())).scalar_one()
        if many > MAX_SEARCHED:
            raise CodeError(f"There are more than {MAX_SEARCHED:,} {t['name']} to go through. Search by the key or by a text, or follow a link")
        self._went(many)
        found = []
        for r in self.conn.execute(sa.select(T.objects).where(*where).order_by(o.key_value, o.id)):
            if all(p["name"] == t["key_property"] or v in (F._typed(F.kind_of(_one(p)), x) for x in lists.each((r.properties or {}).get(p["name"]))) for p, v in want):
                found.append(r)
                if len(found) > P.MAX_LIST:
                    raise CodeError(f"find gives more than {P.MAX_LIST:,} {t['name']}. Say more about which ones are meant")
        return self._met(found)

    def ask_system(self, name: str, values: dict[str, Any]) -> Any:
        return self.outside.ask(name, values)

    def ask_model(self, question: str, gives: Any, values: dict[str, Any], reads: dict[str, tuple[str, ...]], calls: dict[str, P.Usable],
                  does: dict[str, P.Usable]) -> Any:
        """What it was read from has to be open to every member, whoever asks. ``view`` sees to that for properties, though not for the names
        and keys of records, which it does not hide."""
        looker = looking.Looker(self, reads, calls, does) if reads or calls or does else None
        if (every := labels.open_types(self.conn, self.ws, None, "viewer")) is not None:
            for tid in sorted((self.told_by() | (looker.type_ids if looker else set())) - every, key=str):
                name = self.types[tid]["name"] if tid in self.types else "a type of record"
                raise CodeError(f"A label closes {name} to some members, so nothing that was read there goes to a model")
        return self.model.ask(question, gives, values, looker)

    def told_by(self) -> set[str | None]:
        """The types of all records that what it knows comes from."""
        return self.sources | {r.object_type_id for r in self.rows.values()} | {tid for tid, _ in self.behind}

    # ----------------------------------------------------------------- changing
    def noted(self) -> tuple[Any, ...]:
        """Every change so far, to go ``back`` to if what comes next stops halfway."""
        return {i: dict(v) for i, v in self.values.items()}, dict(self.made), dict(self.joined), dict(self.cut), dict(self.gone)

    def back(self, noted: tuple[Any, ...]) -> None:
        values, made, joined, cut, gone = noted
        self.values, self.made, self.joined, self.cut, self.gone = {i: dict(v) for i, v in values.items()}, dict(made), dict(joined), dict(cut), dict(gone)

    def _fits(self, t: dict, p: dict, v: Any) -> None:
        kind, got = F.kind_of(p), P._kind(v)
        if v in (None, ""):
            raise CodeError(f"{p['name']} of {t['name']} needs a value, and got a blank")
        if got != kind:
            raise CodeError(f"{p['name']} of {t['name']} is a {kind}, and got a {got}")
        if isinstance(v, str) and len(v) > 2_000:
            raise CodeError(f"{p['name']} can have 2,000 characters")

    def _set(self, record_id: str, type_id: str, values: dict[str, Any]) -> None:
        t = self.types[type_id]
        for name, v in values.items():
            p = self.property_of(type_id, name)
            if p["name"] == t["key_property"]:
                raise CodeError(f"{p['name']} identifies each {t['name']}, so it cannot be changed")
            self._fits(t, p, v)
            self.behind.add((type_id, p["name"]))
            self.values.setdefault(record_id, {})[p["name"]] = v

    def _here(self, record: Record) -> None:
        if record.id in self.gone:
            raise CodeError(f"{record.title} is deleted by this function, so it cannot be changed or linked")

    def _full(self) -> None:
        if len(self.values.keys() | self.made.keys()) + len(self.joined) + len(self.cut) + len(self.gone) > MAX_CHANGES:
            raise CodeError(f"The function changes more than {MAX_CHANGES} records and links. That is the most for one action")

    def change(self, record: Record, values: dict[str, Any]) -> None:
        self._here(record)
        if not values:
            raise CodeError("change needs at least one property, as in change(record, amount=5)")
        self._set(record.id, record.type_id, values)
        self._full()

    def create(self, type_name: str, values: dict[str, Any]) -> Record:
        t = self.type_named(type_name)
        if t["origin"] in FIXED or not t["key_property"]:
            raise CodeError(f"A function cannot create a {t['name']}")
        rest = {k: v for k, v in values.items() if v not in (None, "")}  # what is not known is left out, as in a form
        key = next((rest.pop(k) for k in list(rest) if self.property_of(t["id"], k)["name"] == t["key_property"]), None)
        if key is not None:
            key = CF.plain(key)
            text = creation._given_key(t, key)
            if any(tid == t["id"] and k is not None and normalize_key(k) == text for tid, k in self.made.values()):
                raise CodeError(f"It creates {t['name']} {key} twice")
            self._question()
            creation._same(self.conn, self.ws, t, text)
        new = Record(f"new:{len(self.made) + 1}", t["id"], str(key) if key is not None else f"new {t['name']}")
        self.made[new.id] = (t["id"], key)
        self._set(new.id, t["id"], rest)
        self._full()
        return new

    def delete(self, record: Record) -> None:
        if record.id in self.made:
            raise CodeError("It deletes a record that it has just created")
        if self.types[record.type_id]["origin"] in FIXED:
            raise CodeError(f"DataGram fills in {self.types[record.type_id]['name']} itself, so one cannot be deleted")
        self.gone[record.id] = None
        self._full()

    def _between(self, a: Record, b: Record, name: str | None) -> list[tuple[dict, str, str]]:
        """The link types that join the two, with the source and the target. One between records of a type goes from ``a`` to ``b``."""
        out = [(lt, a.id, b.id) if (lt["source_type_id"], lt["target_type_id"]) == (a.type_id, b.type_id) else (lt, b.id, a.id)
               for lt in self.links if (lt["source_type_id"], lt["target_type_id"]) in ((a.type_id, b.type_id), (b.type_id, a.type_id))
               and (name is None or lt["name"].casefold() == name.casefold())]
        if not out:
            both = f"{self.types[a.type_id]['name']} and {self.types[b.type_id]['name']}"
            raise CodeError(f"There is no link{f' called {name}' if name else ''} between {both}")
        return out

    def _joins(self, lt: dict, source: str, target: str) -> str | None:
        if source in self.made or target in self.made:
            return None
        self._question()
        self.followed.add((lt["id"], "source", source))
        k = T.links.c
        return self.conn.execute(sa.select(k.id).where(k.workspace_id == self.ws, k.link_type_id == lt["id"], k.status == "active",
                                                       k.source_id == source, k.target_id == target)).scalar()

    def link(self, a: Record, b: Record, name: str | None = None) -> None:
        self._here(a)
        self._here(b)
        if a.id == b.id:
            raise CodeError(f"{a.title} cannot be linked to itself")
        ways = self._between(a, b, name)
        if len(ways) > 1:
            raise CodeError(f"There are several links between them. Say which one, as in link(a, b, \"{ways[0][0]['name']}\")")
        lt, source, target = ways[0]
        have = self._joins(lt, source, target)
        if have in self.cut:
            del self.cut[have]
        elif have is None:
            self.joined[lt["id"], source, target] = None
            self._full()

    def unlink(self, a: Record, b: Record, name: str | None = None) -> None:
        ways = self._between(a, b, name)
        mine = [w for w in ways if (w[0]["id"], w[1], w[2]) in self.joined]
        there = [(have, w) for w in ways if (have := self._joins(*w)) and have not in self.cut]
        if len(mine) + len(there) != 1:
            raise CodeError(f"{a.title} and {b.title} do not have this link" if not mine and not there else
                            f"{a.title} and {b.title} have several links. Say which one to remove")
        if mine:
            del self.joined[mine[0][0]["id"], mine[0][1], mine[0][2]]
        else:
            self.cut[there[0][0]] = there[0][1]
            self._full()

    # ----------------------------------------------------------------- what comes out
    def plan(self) -> list[dict]:
        """Every change, in the order in which they are made. A record that has the value already is not in it."""
        def named(i: str) -> dict:
            if i in self.made:
                tid, key = self.made[i]
                alike = [n for n, (t, k) in self.made.items() if t == tid and k is None]
                return {"id": i, "title": f"{self.types[tid]['name']} {key}" if key is not None else
                        f"new {self.types[tid]['name']}" + (f" {alike.index(i) + 1}" if len(alike) > 1 else "")}
            return {"id": i, "title": self.rows[i].title}

        def said(i: str, tid: str) -> dict:
            return {"type": self.types[tid]["name"], "object_type_id": tid, **named(i)}
        out: list[dict] = [{"op": "create", **said(i, tid), "key": key, "values": [
            {"property": p, "value": jsonable(CF.plain(v))} for p, v in self.values.get(i, {}).items()]} for i, (tid, key) in self.made.items()]
        for i, values in self.values.items():
            if i in self.made or i in self.gone:
                continue
            was = self.rows[i].properties or {}
            kinds = {p["name"]: F.kind_of(p) for p in self.types[self.rows[i].object_type_id]["properties"]}
            new = [{"property": p, "value": jsonable(CF.plain(v)), "was": jsonable(was.get(p))} for p, v in values.items() if F._typed(kinds[p], was.get(p)) != v]
            if new:
                out.append({"op": "change", **said(i, self.rows[i].object_type_id), "values": new})
        out += [{"op": "unlink", "link_id": i, "link": lt["name"], "source": named(s), "target": named(t)} for i, (lt, s, t) in self.cut.items()
                if s not in self.gone and t not in self.gone]
        names = {lt["id"]: lt["name"] for lt in self.links}
        out += [{"op": "link", "link_type_id": i, "link": names[i], "source": named(s), "target": named(t)} for i, s, t in self.joined if s not in self.gone and t not in self.gone]
        out += [{"op": "delete", **said(i, self.rows[i].object_type_id)} for i in self.gone]
        return out


# --------------------------------------------------------------------------- saving
def touches(conn: Connection, ws: str, names: set[str], type_id: str) -> list[str]:
    """The properties of a type that these functions read or change, as far as their code tells: a record in a loop can be of
    any type, so a property that is used on one counts for every type that has it."""
    if not names:
        return []
    ready, t = CF.ready(conn, ws), G._type_map(conn, ws)[type_id]
    names = _with_behind(names, ready)
    have, before = {p["name"] for p in t["properties"]}, current_names(t["properties"])
    used = {before.get(p, p) for n in names if n in ready for word, props, _ in ready[n].names
            if not word or word.casefold() == t["name"].casefold() for p in props}
    used |= {before.get(p, p) for n in names if n in ready for p in ready[n].words}  # customer["Credit limit"]
    return sorted(used & have)


def _with_behind(names: set[str], ready: dict[str, P.Function]) -> set[str]:
    """Also those that a model may run for them, which work on records of their own."""
    return names.union(*(P.behind(ready[n], ready) for n in names if n in ready))


def about(conn: Connection, ws: str, names: set[str], type_id: str) -> list[str | None]:
    """``touches``, or None alone for a type of which they read the records and no property, as ``len(find(Booking))`` does."""
    if used := touches(conn, ws, names, type_id):
        return [*used]
    ready, own = CF.ready(conn, ws), G._type_map(conn, ws)[type_id]["name"].casefold()
    return [None] if any(word.casefold() == own for n in _with_behind(names, ready) if n in ready for word, _, _ in ready[n].names) else []


def names_problem(conn: Connection, ws: str, f: P.Function) -> str | None:
    """A type or property that the function names and that is not there, or that it cannot use."""
    if not f.on_records:
        return None
    world = World(conn, ws)
    for word, props, line in f.names:
        try:
            if not word:  # a record in a loop can be of any type, so a name is wrong only if no type has it
                for p in props:
                    world.property_of_any(p)
                continue
            t = world.type_named(word)
            for p in props:
                world.property_of(t["id"], p)
        except CodeError as exc:
            return str(CodeError(str(exc), line))
    return outside.problem(conn, ws, f.asks)


def _own(e: CodeEdit) -> Lookup:
    """Its inputs, in the form that ``lookups`` reads."""
    return Lookup.model_construct(name=e.function, label="", inputs=e.inputs)


def check(conn: Connection, ws: str, d: ActionDefinition) -> None:
    """Refuse a function that could never run in this action, while the owner can still correct it."""
    CF.hold_all(conn, ws)
    ready = CF.ready(conn, ws)
    for e in [e for e in d.edits if isinstance(e, CodeEdit)]:
        f = _named(conn, ws, ready, e.function)
        if f.gives != P.CHANGES:
            raise ActionError(f"{f.use} gives a {f.gives}. To decide what an action changes it has to give changes, as in -> changes")
        _fill(conn, ws, d, _own(e), f)
    for k in d.lookups:
        if k.function:
            f = _named(conn, ws, ready, k.function)
            if f.gives != LU._KINDS.get(k.type, F.TEXT):
                raise ActionError(f"{f.use} gives {'' if f.gives == P.CHANGES else 'a '}{f.gives}, and {LU._called(k)} is said to be a {k.type}")
            _fill(conn, ws, d, k, f)


def _named(conn: Connection, ws: str, ready: dict[str, P.Function], name: str) -> P.Function:
    if (f := ready.get(name)) is None:
        raise ActionError(f"There is no function {name!r}")
    for one in (f, *(ready[n] for n in sorted(P.behind(f, ready)))):
        if problem := names_problem(conn, ws, one):
            raise ActionError(f"{one.name}: {problem}")
    return f


def _fill(conn: Connection, ws: str, d: ActionDefinition, k: Lookup, f: P.Function) -> None:
    """Refuse inputs that are missing, or that hold something else than the function asks for."""
    types, given = G._type_map(conn, ws), {i.name: i for i in k.inputs}
    if odd := given.keys() - {n for n, _, _ in f.inputs}:
        raise ActionError(f"{f.use} has no input {min(odd)}")
    if left := next((n for n, _, blank in f.inputs if n not in given and not blank), None):
        raise ActionError(f"Say what fills in {left} of {f.use}")
    mine = {p["name"]: F.kind_of(p) for p in types[d.object_type_id]["properties"]}
    if gone := next((i.property for i in k.inputs if i.property and i.property not in mine), None):
        raise ActionError(f"The function reads {gone!r}, which is not a property of the object")
    if hidden := next((i.property for i in k.inputs if i.property and View.load(conn, ws).hides(d.object_type_id, i.property)), None):
        raise ActionError(f"{hidden} is hidden from some members, so an action cannot work something out with it", 409)
    records = {p.name: p.object_type_id for p in d.parameters if p.type == "object"}
    kinds = LU._kinds(d, k, mine, {n: kind for n, kind, _ in f.inputs})
    for name, kind, _ in f.inputs:
        if (i := given.get(name)) is None:
            continue
        if i.special == "object_id" or i.parameter in records:
            about = d.object_type_id if i.special == "object_id" else records[i.parameter or ""] or ""
            if about not in types:
                raise ActionError(f"Say which type of record {i.parameter} is, so that {f.name} can work with it")
            got = P.record_of(types[about]["name"])
        else:
            got = kinds[name]
        if got.casefold() != kind.casefold():
            raise ActionError(f"{name} of {f.name} is a {kind}, and would get a {got}")


# --------------------------------------------------------------------------- running
def work_out(conn: Connection, ws: str, d: ActionDefinition, obj: Any, given: dict, seen: dict | None, lock: bool = True) -> tuple[list[dict], list[list[str]]]:
    """The plan, and every [type, property] behind it. ``given`` holds the inputs and what the lookups found.

    With ``lock``, every record and link that the function has read is locked and it runs once more, so that nobody changes
    one of them between the plan and the edits. With ``seen``, anything but the plan that was shown is refused."""
    e = next((e for e in d.edits if isinstance(e, CodeEdit)), None)
    if e is None:
        return [], []
    world, plan = _run(conn, ws, d, e, obj, given)
    if lock:
        _hold(conn, world)
        again, plan_now = _run(conn, ws, d, e, obj, given, world.outside.said)
        if plan_now != plan or _reaches_more(again, world):
            raise LinkedError(MOVED, 409)
        world.behind |= again.behind  # it can come to the same plan another way
    if seen is not None and seen.get(CODE) != digest(plan):
        raise ActionError("What the function would change is not the same any more. Look at the new list and send it again", 409)
    if not plan:
        raise LinkedError(f"{e.function} found nothing to change", 409)
    return plan, [list(p) for p in sorted(world.behind)]


def _hold(conn: Connection, world: World) -> None:
    """Lock what a run has read. A new link needs both of its records, so with those locked nobody can add one either."""
    o, k = T.objects.c, T.links.c
    ways: dict[tuple[str, str], list[str]] = {}
    for link_type, own, record in sorted(world.followed):
        ways.setdefault((link_type, own), []).append(record)
    try:
        # A savepoint, so the caller can still record the refusal after a deadlock.
        with conn.begin_nested() if conn.dialect.name == "postgresql" else nullcontext():
            for some in L._parts(world.rows):
                conn.execute(sa.select(o.id).where(o.id.in_(some)).order_by(o.id).with_for_update()).all()
            for (link_type, own), records in ways.items():
                end = k.source_id if own == "source" else k.target_id
                for some in L._parts(records):
                    conn.execute(sa.select(k.id).where(k.link_type_id == link_type, k.status == "active", end.in_(some)).order_by(k.id).with_for_update()).all()
    except sa.exc.OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) != "40P01":
            raise
        raise LinkedError(MOVED, 409) from exc


def _reaches_more(again: World, world: World) -> bool:
    return not (again.rows.keys() <= world.rows.keys() and again.followed <= world.followed)


def planned(world: World) -> list[dict]:
    """The changes that a function asked for, unless a link has no room for one."""
    if not world.cut:  # a link that is removed can make room for another one, which shows when they are made
        for lt, *ends in world.joined:
            if why := link_limits.problem(world.conn, world.ws, lt, *(None if i in world.made else i for i in ends)):
                raise LinkedError(why, 409)
    return world.plan()


def _run(conn: Connection, ws: str, d: ActionDefinition, e: CodeEdit, obj: Any, given: dict, said: dict[str, bytes] | None = None) -> tuple[World, list[dict]]:
    world = _work(conn, ws, d, _own(e), e.function, P.CHANGES, obj, given, said)[0]
    return world, planned(world)


def value(conn: Connection, ws: str, d: ActionDefinition, k: Lookup, obj: Any, given: LU.Given, lock: bool = True) -> tuple[Any, list[tuple[str, str]], set[str | None]]:
    """The one value that a function works out for a lookup, the [type, property] pairs behind it, and the types that it comes from.
    ``lock`` as for ``work_out``."""
    def run(said: dict[str, bytes] | None = None) -> tuple[World, Any]:
        return _work(conn, ws, d, k, k.function or "", LU._KINDS.get(k.type, F.TEXT), obj, given, said)
    world, v = run()
    if lock and world.rows:
        _hold(conn, world)
        again, now = run(world.outside.said)
        if now != v or _reaches_more(again, world):
            raise LinkedError(MOVED, 409)
        world.behind |= again.behind
        world.sources |= again.sources
    return CF.plain(v), sorted(world.behind), world.told_by()


def _work(conn: Connection, ws: str, d: ActionDefinition, k: Lookup, name: str, gives: str, obj: Any, given: dict, said: dict[str, bytes] | None = None) -> tuple[World, Any]:
    """Run the function with its inputs filled in. Nothing is written: what it wants to change is in the world."""
    ready, own = CF.ready(conn, ws), {i.name: i for i in k.inputs}
    f = ready.get(name)
    if f is None or f.gives != gives or own.keys() - {n for n, _, _ in f.inputs} or any(n not in own and not blank for n, _, blank in f.inputs):
        raise ActionError(f"The function {name} is gone, no longer works or has other inputs than when this action was made", 409)
    world = World(conn, ws, said=said)
    world.model.name = name
    for i in k.inputs:  # a value of a record, or one that a lookup found before, comes without the record
        if i.property or i.special == "object_id":
            world.sources.add(obj.object_type_id)
        if i.lookup:
            world.sources |= given.of[i.lookup] if isinstance(given, LU.Given) else {None}
    mine = {p["name"]: F.kind_of(p) for p in world.types[obj.object_type_id]["properties"]}
    kinds, plain = LU._kinds(d, k, mine, {n: kind for n, kind, _ in f.inputs}), LU._given(k, {}, obj, given, world.view) or {}
    world.behind |= {(obj.object_type_id, i.property) for i in k.inputs if i.property}
    values: list[Any] = []
    for name, kind, blank in f.inputs:
        v: Any = plain.get(name)
        if v is not None:
            v = world.record(str(v)) if kind.endswith(" record") else F._typed(kinds[name], v)
        if v is None and not blank:
            if gives != P.CHANGES:
                return world, None  # as with a formula
            raise ActionError(f"{f.name} needs {name}, and there is no value for it", 409)
        if isinstance(v, Record) and P.record_of(world.types[v.type_id]["name"]).casefold() != kind.casefold():
            raise ActionError(f"{name} of {f.name} is a {kind}, and {v.title} is not", 409)
        if v is not None and own[name].special != "object_id" and not isinstance(v, Record) and P._kind(v) != kind:
            raise ActionError(f"{name} of {f.name} is a {kind}, and got a {P._kind(v)}", 409)
        values.append(v)
    try:
        return world, f.call_on(world, values, T.now().date(), ready)
    except CodeError as exc:
        raise ActionError(f"{f.name} could not work it out: {exc}", 409) from exc


def digest(plan: list[dict]) -> str:
    """What a person who saw the plan sends back. It stays exact where a browser would round a long number."""
    return hashlib.sha256(json.dumps(jsonable(plan), sort_keys=True).encode()).hexdigest()


def shown(plan: list[dict]) -> list[dict]:
    """The plan for a page, with long numbers as text."""
    return [{**c, **({"values": [{k: AX.exact(x) for k, x in v.items()} for v in c["values"]]} if "values" in c else {})} for c in plan]


def apply(conn: Connection, ws: str, plan: list[dict], actor: str, note: str) -> list[dict]:
    """Make the changes, and say how to undo each of them."""
    effects: list[dict] = []
    ids: dict[str, str] = {}
    for c in plan:
        if c["op"] == "create":
            made = creation.create(conn, ws, CreateEdit.model_construct(object_type_id=c["object_type_id"], link_type_id=None, direction="in"), None,
                                   c["key"], {v["property"]: v["value"] for v in c["values"]}, actor, note)
            ids[c["id"]] = made["object_id"]
            effects.append(made)
        elif c["op"] == "change":
            effects += [{**AX.set_property(conn, ws, c["id"], v["property"], v["value"], actor, note), "object_type_id": c["object_type_id"]} for v in c["values"]]
        elif c["op"] == "unlink":
            effects.append(AX.remove_link(conn, ws, c["link_id"]))
        elif c["op"] == "link":
            source, target = (ids.get(c[end]["id"], c[end]["id"]) for end in ("source", "target"))
            effects.append({"op": "add_link", "link_id": AX.connect(conn, ws, c["link_type_id"], source, target, actor),
                            "source_id": source, "target_id": target, "name": c["link"]})
        else:
            effects.append(AX.delete_object(conn, ws, c["id"], actor))
    return effects
