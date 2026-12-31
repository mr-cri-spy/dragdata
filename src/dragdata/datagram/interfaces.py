"""Interfaces: one shape that several object types share.

A ``Party`` interface can have a name, a phone and a city, and say which property of Customer and
of Supplier holds each one. Search, metrics, rules, the ask box and agents can then use Party
instead of naming every type. An interface stores no values. It only says where to read them, so
every number still leads to the same objects and source rows, and hidden properties stay hidden.

An interface can extend others. ``Buyer`` over ``Party`` has every property of Party and its own, and
Party covers every type that Buyer covers. Only what a person wrote is stored; ``_resolve`` adds the rest.

An interface can also name links. ``documents`` of Party can be the invoices of a customer and the bills of a
supplier, so one metric or one action can follow both. The interface can say where such a link leads, that each
object has at most one, and whether every type must have it.
"""
from __future__ import annotations

import re
from collections.abc import Collection
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import conditions, link_limits
from . import db as T
from . import graphops as G
from .actions import ActionError, PropName, _Strict
from .lists import element
from .pipeline import _record_ontology_change
from .visibility import View

if TYPE_CHECKING:
    from .formulas import Calculated

Kind = Literal["text", "integer", "decimal", "date", "datetime", "boolean", "email"]
_FITS = {"decimal": {"integer", "decimal"}, "integer": {"integer"}, "date": {"date", "datetime"},
         "datetime": {"date", "datetime"}, "boolean": {"boolean"}, "email": {"email"}}


def fits(kind: str, have: str | None) -> bool:
    """Whether a property that holds ``have`` can stand for one that is said to be a ``kind``. Several values are not one."""
    return have in _FITS[kind] if kind in _FITS else element(have) is None or have == kind


class InterfaceProperty(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    type: Kind = "text"
    required: bool = False


class InterfaceLink(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9]{0,39}$")  # no underscore, so it is never taken for a link type's id
    to: str | None = Field(default=None, max_length=40)  # the object type or the interface it leads to, or anything
    one: bool = False  # each object has at most one
    required: bool = True  # every type has it


class OwnLink(_Strict):
    """The link type that a shared link stands for on one object type."""
    link_type_id: str = Field(max_length=40)
    direction: Literal["out", "in"]  # "out" when objects of this type are the link's source


class Implementation(_Strict):
    object_type_id: str = Field(max_length=40)
    properties: dict[str, PropName]  # interface property -> property of this type
    links: dict[str, OwnLink] = Field(default_factory=dict)  # interface link -> link of this type


class InterfaceDefinition(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9]{1,59}$")
    description: str = Field(default="", max_length=1000)
    extends: list[str] = Field(default_factory=list, max_length=5)  # ids of other interfaces
    properties: list[InterfaceProperty] = Field(max_length=30)
    links: list[InterfaceLink] = Field(default_factory=list, max_length=10)
    implementations: list[Implementation] = Field(max_length=50)  # none, when others that extend it cover the types

    @model_validator(mode="after")
    def _shape(self) -> InterfaceDefinition:
        names = {p.name for p in self.properties}
        if not names and not self.extends:
            raise ValueError("Add at least one property")
        if len({n.casefold() for n in names}) != len(self.properties):
            raise ValueError("Two properties have the same name")
        links = {x.name for x in self.links}
        if len({n.casefold() for n in links}) != len(self.links):
            raise ValueError("Two links have the same name")
        if len({i.object_type_id for i in self.implementations}) != len(self.implementations):
            raise ValueError("An object type is listed twice")
        for i in self.implementations:
            if (extra := set(i.properties) - names) and not self.extends:  # else checked with the inherited ones
                raise ValueError(f"{sorted(extra)[0]!r} is not a property of this interface")
            if (extra := set(i.links) - links) and not self.extends:
                raise ValueError(f"{sorted(extra)[0]!r} is not a link of this interface")
        return self


def _stored(d: InterfaceDefinition) -> dict:
    """``d`` as it is saved. Keys with nothing to say are left out, so an older DataGram can still read it."""
    out = d.model_dump(mode="json")
    for part in (out, *out["implementations"]):
        for key in ("extends", "links"):
            if not part.get(key, True):
                del part[key]
    for x in out.get("links", []):
        for key, usual in _USUAL.items():
            if x[key] == usual:
                del x[key]
    return out


_USUAL = {"to": None, "one": False, "required": True}  # what a shared link says when it says nothing


def _link_map(conn: Connection, ws: str) -> dict[str, dict]:
    """The link types with their limits, as ``_problem`` reads them."""
    held = link_limits.limits(conn, ws)
    return {k: {**lt, **held.get(k, {})} for k, lt in G._link_type_map(conn, ws).items()}


def _unfit(t: dict, x: dict, own: dict, types: dict[str, dict], links: dict[str, dict], shapes: dict[str, dict]) -> str | None:
    """Why the link ``own`` of type ``t`` cannot be its shared link ``x``."""
    lt = links.get(own["link_type_id"])
    out = own["direction"] == "out"
    near, far = ("source_type_id", "target_type_id") if out else ("target_type_id", "source_type_id")
    if lt is None or lt["status"] == "rejected" or lt[near] != t["id"] or types[lt[far]]["status"] == "rejected":
        return f"{t['name']} no longer has the link that is its {x['name']}"
    if (to := x.get("to")) and lt[far] != to and lt[far] not in {i["object_type_id"] for i in shapes.get(to, {}).get("implementations", ())}:
        return f"{x['name']} must lead to {shapes[to]['name'] if to in shapes else types[to]['name']}, but the one of {t['name']} leads to {types[lt[far]]['name']}"
    if x.get("one") and not lt.get("one_target" if out else "one_source"):
        return (f"Each object may have only one {x['name']}, but “{lt['name']}” has no such limit. "
                f"Under Link types, choose one {types[lt[far]]['name']} for each {t['name']}")
    return None


def _problem(shape: dict, types: dict[str, dict], links: dict[str, dict], shapes: dict[str, dict]) -> str | None:
    """Why the interface cannot be used as written, for example after a property was renamed."""
    if shape["clash"]:
        why, tid = shape["clash"]
        return why.replace("{type}", types[tid]["name"] if tid in types else "An object type")
    if not shape["implementations"]:
        return "It needs at least one object type"
    for x in shape["links"]:
        to = x.get("to")
        if to and to not in shapes and types.get(to, {"status": "rejected"})["status"] == "rejected":
            return f"What {x['name']} leads to is no longer in the ontology"
    for i in shape["implementations"]:
        t = types.get(i["object_type_id"])
        if t is None or t["status"] == "rejected":
            return f"{t['name'] if t else 'An object type'} is no longer in the ontology"
        kinds = {p["name"]: p.get("type") for p in t["properties"]}
        for p in shape["properties"]:
            mine = i["properties"].get(p["name"])
            if mine is None:
                if p["required"]:
                    return f"{t['name']} does not say which property is its {p['name']}"
            elif mine not in kinds:
                return f"{t['name']} has no property {mine}"
            elif not fits(p["type"], kinds[mine]):
                return f"{p['name']} is a {p['type']}, but {mine} of {t['name']} is a {kinds[mine]}"
        for x in shape["links"]:
            own = i["links"].get(x["name"])
            if own is None:
                if x.get("required", True):
                    return f"{t['name']} does not say which link is its {x['name']}"
            elif why := _unfit(t, x, own, types, links, shapes):
                return why
    return None


# --------------------------------------------------------------------------- interfaces that extend others
def _above(rows: dict[str, dict], clash: dict[str, tuple[str, str]]) -> tuple[dict[str, list[str]], list[str]]:
    """The interfaces each one extends, without circles, and an order that puts those before it."""
    ups: dict[str, list[str]] = {}
    for iid, d in rows.items():
        listed = dict.fromkeys(d.get("extends", []))
        ups[iid] = [up for up in listed if up in rows]
        if len(ups[iid]) < len(listed):
            clash[iid] = ("An interface it extends was deleted", "")
    try:
        return ups, list(TopologicalSorter(ups).static_order())
    except CycleError:
        pass

    def reaches(start: str, goal: str) -> bool:
        seen, todo = {start}, [start]
        while todo:
            if (x := todo.pop()) == goal:
                return True
            todo += [up for up in ups[x] if up not in seen]
            seen.update(ups[x])
        return False

    circular = {(iid, up) for iid in rows for up in ups[iid] if reaches(up, iid)}
    for iid, up in sorted(circular):
        clash.setdefault(iid, (f"{rows[iid]['name']} and {rows[up]['name']} extend each other", ""))
    ups = {iid: [up for up in above if (iid, up) not in circular] for iid, above in ups.items()}
    return ups, list(TopologicalSorter(ups).static_order())


def _resolve(rows: dict[str, dict]) -> dict[str, dict]:
    """Each interface with what it inherits: properties from those it extends, types from those that extend it.

    ``clash`` says why the parts do not fit together, and about which type. Each interface is worked out
    once, from the finished ones next to it, however many ways lead to it."""
    clash: dict[str, tuple[str, str]] = {}
    ups, order = _above(rows, clash)
    properties: dict[str, dict[str, dict]] = {}
    links: dict[str, dict[str, dict]] = {}
    for iid in order:
        found: dict[str, dict] = {}
        taken: dict[str, dict] = {}  # the same, by name without capitals
        for up in ups[iid]:
            for p in properties[up].values():
                p = {**p, "source": p.get("source") or rows[up]["name"]}
                have = taken.setdefault(p["name"].casefold(), p)
                if have["name"] != p["name"]:
                    clash.setdefault(iid, (f"{have['name']} from {have['source']} and {p['name']} from {p['source']} "
                                           "differ only in capital letters", ""))
                elif have["type"] != p["type"]:
                    clash.setdefault(iid, (f"{p['name']} is a {have['type']} in {have['source']} and a {p['type']} in {rows[up]['name']}", ""))
                have["required"] = have["required"] or p["required"]
                found.setdefault(p["name"], have)
        for p in rows[iid]["properties"]:
            if theirs := taken.get(p["name"].casefold()):
                clash.setdefault(iid, (f"{p['name']} already comes from {theirs['source']}", ""))
            found.setdefault(p["name"], dict(p))
        properties[iid] = found
        named: dict[str, dict] = {}
        links[iid] = {}
        for up in ups[iid]:
            for x in links[up].values():
                have = named.setdefault(x["name"].casefold(), {**x, "source": x.get("source") or rows[up]["name"]})
                if have["name"] != x["name"]:
                    clash.setdefault(iid, (f"The links {have['name']} from {have['source']} and {x['name']} from "
                                           f"{x.get('source') or rows[up]['name']} differ only in capital letters", ""))
                if have.get("to") and x.get("to") and have["to"] != x["to"]:
                    clash.setdefault(iid, (f"{have['name']} leads to one thing in {have['source']} and to another in {rows[up]['name']}", ""))
                # What either of them asks for is asked for here.
                asked = {"to": have.get("to") or x.get("to"), "one": have.get("one", False) or x.get("one", False),
                         "required": have.get("required", True) or x.get("required", True)}
                for key, usual in _USUAL.items():
                    have.pop(key, None)
                    if asked[key] != usual:
                        have[key] = asked[key]
                links[iid].setdefault(x["name"], have)
        for x in rows[iid].get("links", []):
            if theirs := named.get(x["name"].casefold()):
                clash.setdefault(iid, (f"The link {x['name']} already comes from {theirs['source']}", ""))
            links[iid].setdefault(x["name"], dict(x))

    below: dict[str, list[str]] = {iid: [] for iid in rows}
    for low in rows:
        for up in ups[low]:
            below[up].append(low)
    covers: dict[str, dict[str, tuple[str, dict, dict]]] = {}  # type id -> (who lists it, its properties, its links)
    for iid in reversed(order):
        # A name that is no longer inherited is passed over, so a property or link can be taken off the one above.
        def kept(where: str, m: dict, ln: dict, iid: str = iid) -> tuple[str, dict, dict]:
            return (where, {k: v for k, v in m.items() if k in properties[iid]}, {k: v for k, v in ln.items() if k in links[iid]})
        mine = {i["object_type_id"]: kept(rows[iid]["name"], i["properties"], i.get("links", {}))
                for i in rows[iid]["implementations"]}
        for low in below[iid]:
            for tid, low_one in covers[low].items():
                where, *same = kept(*low_one)
                if list(mine.setdefault(tid, (where, same[0], same[1]))[1:]) != same:
                    clash.setdefault(iid, (f"{{type}} is matched differently in {mine[tid][0]} and {where}. "
                                           "List it in only one of them", tid))
        covers[iid] = mine
    return {iid: {"name": rows[iid]["name"], "properties": list(properties[iid].values()), "links": list(links[iid].values()), "clash": clash.get(iid),
                  "implementations": [{"object_type_id": tid, "properties": m, "links": ln,
                                       **({} if where == d["name"] else {"source": where})}
                                      for tid, (where, m, ln) in covers[iid].items()]} for iid, d in rows.items()}


def _rows(conn: Connection, ws: str) -> dict[str, Any]:
    i = T.interfaces
    return {r.id: r for r in conn.execute(sa.select(i).where(i.c.workspace_id == ws).order_by(i.c.name))}


def _one_at_a_time(conn: Connection, ws: str) -> None:
    """Interfaces depend on each other, so two changes in one workspace wait for each other."""
    w = T.workspaces.c.id
    conn.execute(sa.select(w).where(w == ws).with_for_update(key_share=True)).all()


# --------------------------------------------------------------------------- definitions
def save(conn: Connection, ws: str, d: InterfaceDefinition, user: dict) -> str:
    _one_at_a_time(conn, ws)
    types, ltypes, i, rows = G._type_map(conn, ws), _link_map(conn, ws), T.interfaces, _rows(conn, ws)
    if any(t["name"].casefold() == d.name.casefold() for t in types.values()):
        raise ActionError(f"An object type is already called {d.name}", 409)
    if set(d.extends) - set(rows):
        raise ActionError("An interface it extends does not exist")
    old = next((r for r in rows.values() if r.name.casefold() == d.name.casefold()), None)
    if old and old.definition.get("extends") and "extends" not in d.model_fields_set:  # a page from before the update
        raise ActionError(f"{d.name} extends another interface, and this request does not say so. Reload the page and try again", 409)
    if old and old.definition.get("links") and "links" not in d.model_fields_set:
        raise ActionError(f"{d.name} names shared links, and this request does not say so. Reload the page and try again", 409)
    ruled = {x["name"]: x for x in (old.definition.get("links", []) if old else [])}
    if quiet := next((x.name for x in d.links if set(_USUAL) & set(ruled.get(x.name, {})) - x.model_fields_set), None):
        raise ActionError(f"The link {quiet} of {d.name} has rules, and this request does not mention them. Reload the page and try again", 409)
    iid = old.id if old else T.new_id("if")
    definition = _stored(d)
    now = {k: r.definition for k, r in rows.items()}
    before, after = _resolve(now), _resolve({**now, iid: definition})
    if iid in d.extends:
        raise ActionError("An interface cannot extend itself")
    if problem := _problem(after[iid], types, ltypes, after):
        raise ActionError(problem)
    names = {p["name"] for p in after[iid]["properties"]}
    for x in d.implementations:
        if extra := set(x.properties) - names:
            raise ActionError(f"{sorted(extra)[0]!r} is not a property of this interface")
        if extra := set(x.links) - {y["name"] for y in after[iid]["links"]}:
            raise ActionError(f"{sorted(extra)[0]!r} is not a link of this interface")
    if empty := [p.name for p in d.properties if not any(p.name in x["properties"] for x in after[iid]["implementations"])]:
        raise ActionError(f"No object type provides {empty[0]!r}")
    if nobody := [x.name for x in d.links if not any(x.name in y["links"] for y in after[iid]["implementations"])]:
        raise ActionError(f"No object type has the link {nobody[0]!r}")
    _still_work(conn, ws, types, ltypes, rows, before, after, iid)
    values = {"name": d.name, "definition": definition, "updated_at": T.now()}
    if old:
        conn.execute(i.update().where(i.c.id == iid).values(version=old.version + 1, **values))
    else:
        conn.execute(i.insert().values(id=iid, workspace_id=ws, version=1, created_by=user["id"], created_at=T.now(), **values))
    _record_ontology_change(conn, ws, {"op": f"{'update' if old else 'create'}_interface", "name": d.name,
                                       "types": [types[x.object_type_id]["name"] for x in d.implementations]},
                            actor=user["email"])
    return iid


def _still_work(conn: Connection, ws: str, types: dict, links: dict, rows: dict, before: dict, after: dict, changed: str) -> None:
    """Refuse a change that takes something away from a metric, a rule, an action or another interface."""
    for iid, shape in after.items():
        if iid not in before:
            continue
        gone = _offers(before[iid]) - _offers(shape)
        # An interface may be told to cover less. One that only relied on the changed one may not lose a type quietly.
        left = set() if iid == changed else (
            {x["object_type_id"] for x in before[iid]["implementations"]} - {x["object_type_id"] for x in shape["implementations"]})
        for title, used in _users(conn, ws, iid) if gone or left else ():
            if lost := sorted(x for x in gone if x in used):
                raise ActionError(f"{title!r} uses {lost[0]}. Edit or delete it first", 409)
            if missing := sorted(types[t]["name"] for t in left if t in types):
                raise ActionError(f"{title!r} uses {rows[iid].name}, which would no longer cover {missing[0]}. "
                                  f"List {missing[0]} in {rows[iid].name} first", 409)
        if iid != changed and (problem := _problem(shape, types, links, after)) and not _problem(before[iid], types, links, before):
            raise ActionError(f"{rows[iid].name} would stop working: {problem}", 409)


def _offers(shape: dict) -> set[str]:
    """What a definition can use: the shared properties, and the shared links as ``_link`` writes them."""
    return {p["name"] for p in shape["properties"]} | {_link(x["name"]) for x in shape["links"]}


def _link(name: str) -> str:
    return f"the link {name}"


def limit_needed(conn: Connection, ws: str, link_type_id: str, new: dict[str, bool]) -> str | None:
    """Why the limits of a link type cannot become ``new``: an interface says there is at most one.

    Also one that has another problem now, as it would then have two."""
    held = link_limits.limits(conn, ws).get(link_type_id, {})
    for s in _resolve({k: r.definition for k, r in _rows(conn, ws).items()}).values():
        single = {x["name"] for x in s["links"] if x.get("one")}
        for name, own in ((n, o) for i in s["implementations"] for n, o in i["links"].items()):
            side = "one_target" if own["direction"] == "out" else "one_source"
            if name in single and own["link_type_id"] == link_type_id and held.get(side) and not new[side]:
                return f"{s['name']} says that each object has only one such link. Change the interface first"
    return None


def delete(conn: Connection, ws: str, name: str, user: dict) -> None:
    _one_at_a_time(conn, ws)
    i = T.interfaces
    row = conn.execute(sa.select(i).where(i.c.workspace_id == ws, i.c.name == name)).first()
    if row is None:
        raise ActionError("Interface not found", 404)
    if used := _users(conn, ws, row.id):
        raise ActionError(f"{used[0][0]!r} uses {name}. Delete it first", 409)
    rows = _rows(conn, ws)
    if low := next((r.name for r in rows.values() if row.id in r.definition.get("extends", [])), None):
        raise ActionError(f"{low} extends {name}. Edit or delete it first", 409)
    now = {k: r.definition for k, r in rows.items()}
    _still_work(conn, ws, G._type_map(conn, ws), _link_map(conn, ws), rows, _resolve(now), _resolve({k: d for k, d in now.items() if k != row.id}), row.id)
    conn.execute(i.delete().where(i.c.id == row.id))
    _record_ontology_change(conn, ws, {"op": "delete_interface", "name": name}, actor=user["email"])


def in_words(link: dict, types: dict[str, dict], shapes: list[dict]) -> str:
    """What the interface asks of a shared link, as an agent reads it."""
    names = {**{k: t["name"] for k, t in types.items()}, **{s["id"]: s["name"] for s in shapes}}
    return "; ".join([f"leads to {names.get(link.get('to') or '', '?')}"] * bool(link.get("to"))
                     + ["at most one for each object"] * link.get("one", False)
                     + ["not every type has it"] * (not link.get("required", True)))


def _users(conn: Connection, ws: str, iid: str) -> list[tuple[str, set[str | None]]]:
    """Each metric, rule and action that uses the interface, with the shared properties and links it needs."""
    m, a = T.measures.c, T.action_types.c
    found = [(r.title, {r.definition.get("property"), r.definition.get("times"), r.definition.get("group_by"), r.definition.get("then_by"),
                       *(_link(c["link_type_id"]) if c.get("link_type_id") else c.get("property")
                         for c in r.definition.get("conditions", []))})
            for r in conn.execute(sa.select(m.title, m.definition).where(m.workspace_id == ws, m.object_type_id == iid))]
    for r in conn.execute(sa.select(a.title, a.definition).where(a.workspace_id == ws, a.status == "active")):
        d = r.definition
        if d["object_type_id"] == iid:
            found.append((r.title, {_link(x["link_type_id"]) if x.get("op") in ("set_linked", "remove_link") else x.get("property")
                                    for x in (*({"property": p} for p, _ in conditions.reads(d)), *d["edits"], *(v for e in d["edits"] for v in e.get("values", ())), *(i for k in d.get("lookups", ()) for i in k["inputs"]), *(i for e in d["edits"] for i in (e.get("each") or {}).get("inputs", ())), *d.get("notify", ()))}
                          | {p for about, p in conditions.reads_chosen(d) if about == iid}))
        elif any(p.get("object_type_id") == iid for p in d["parameters"]):
            asks = {p["name"] for p in d["parameters"] if p.get("object_type_id") == iid}
            found.append((r.title, {k["property"] for k in d.get("lookups", ()) if k.get("chosen") in asks}
                          | {p for about, p in conditions.reads_chosen(d) if about == iid}))
    return found


def list_interfaces(conn: Connection, ws: str) -> list[dict]:
    """Every interface with all it covers. ``own`` holds the parts written on the interface itself."""
    types, links, rows = G._type_map(conn, ws), _link_map(conn, ws), _rows(conn, ws)
    shapes = _resolve({k: r.definition for k, r in rows.items()})
    return [{**r.definition, "id": k, "version": r.version, "extends": r.definition.get("extends", []),
             "properties": shapes[k]["properties"], "links": shapes[k]["links"],
             "implementations": shapes[k]["implementations"],
             "own": {part: r.definition.get(part, []) for part in ("properties", "links", "implementations")},
             "problem": _problem(shapes[k], types, links, shapes)}
            for k, r in rows.items()]


# --------------------------------------------------------------------------- reading through one
class Way(NamedTuple):
    """A link type as one object type follows it. Without a direction, both ends count."""
    link_type_id: str
    direction: str | None


class Target:
    """What a definition is about: one object type, or an interface over several."""
    calculated: Calculated | None = None  # the formulas of an object type, where a definition may use them

    def __init__(self, ident: str, name: str, properties: list[dict], maps: dict[str, dict[str, str] | None],
                 problem: str | None = None, links: dict[str, dict[str, Way]] | None = None, link_names: Collection[str] = ()):
        self.id, self.name, self.properties, self.maps, self.problem = ident, name, properties, maps, problem
        self.links = links or {}  # of an interface: object type -> shared link -> the type's own
        self.link_names = set(link_names)  # also one that no type has, which counts as zero links

    @property
    def type_ids(self) -> list[str]:
        return list(self.maps)

    @property
    def is_interface(self) -> bool:
        return self.id not in self.maps

    def hides(self, view: View, prop: str) -> bool:
        """True if the reader may not see ``prop`` on any one of the types, or something it is calculated from."""
        if self.calculated and prop in self.calculated.ready:
            return self.calculated.hidden(view, self.id, prop)
        return any(view.hides(tid, prop if m is None else m.get(prop)) for tid, m in self.maps.items())

    def behind(self, prop: str) -> set[str]:
        """The stored properties that ``prop`` is worked out from, or just ``prop``."""
        return self.calculated.behind(prop) if self.calculated else {prop}

    def linked_behind(self, prop: str) -> set[tuple[str, str]]:
        """The (type, stored property) pairs of linked records that ``prop`` is worked out from."""
        return self.calculated.pairs(prop) if self.calculated else set()

    def linked_types(self, prop: str) -> set[str]:
        """The types of linked records that ``prop`` is worked out from, also when it only counts them."""
        if not self.calculated:
            return set()
        return {tid for s in self.calculated.linked_of([prop]).values() for x in s.reach() for tid, _, _ in x.by_type()}

    def way(self, type_id: str, link: str) -> Way | None:
        """The link type that ``link``, an id or on an interface a shared name, stands for on one type.

        ``None`` for a type without a shared link that not every type needs."""
        return self.links[type_id].get(link) if self.is_interface else Way(link, None)

    def read(self, type_id: str, values: dict | None) -> dict[str, Any]:
        m = self.maps[type_id]
        values = values or {}
        return values if m is None else {k: values[v] for k, v in m.items() if v in values}


class Lead(NamedTuple):
    """Where a shared link leads: to one object type, or to the interface that it names."""
    name: str
    type_id: str
    type_name: str
    ends: tuple[tuple[str, str], ...]  # each link type that stands for it, and the end that it leads to


def leads(conn: Connection, ws: str) -> dict[str, list[Lead]]:
    """The shared links of each interface that can be used. One that may lead to anything is there once for each type it leads to."""
    types, links, rows = G._type_map(conn, ws), G._link_type_map(conn, ws), {r["id"]: r for r in list_interfaces(conn, ws) if r["problem"] is None}
    out: dict[str, list[Lead]] = {}
    for iid, row in rows.items():
        found: dict[tuple[str, str], set[tuple[str, str]]] = {}
        for i in row["implementations"]:
            for x in row["links"]:
                if own := i["links"].get(x["name"]):
                    end = "target" if own["direction"] == "out" else "source"
                    to = x["to"] if x.get("to") in rows else links[own["link_type_id"]][f"{end}_type_id"]
                    if to in rows or not (x.get("to") or "").startswith("if_"):  # else the interface there needs a repair
                        found.setdefault((x["name"], to), set()).add((own["link_type_id"], end))
        out[iid] = sorted((Lead(name, to, (rows.get(to) or types[to])["name"], tuple(sorted(ends))) for (name, to), ends in found.items()),
                          key=lambda x: (x.name.casefold(), x.type_name.casefold(), x.type_id))
    return out


def _of_interface(row: dict) -> Target:
    return Target(row["id"], row["name"], row["properties"],
                  {i["object_type_id"]: i["properties"] for i in row["implementations"]}, row["problem"],
                  {i["object_type_id"]: {k: Way(**v) for k, v in i["links"].items()} for i in row["implementations"]},
                  {x["name"] for x in row["links"]})


def target(conn: Connection, ws: str, ident: str) -> Target | None:
    if ident.startswith("if_"):
        return next((_of_interface(r) for r in list_interfaces(conn, ws) if r["id"] == ident), None)
    t = G._type_map(conn, ws).get(ident)
    return Target(t["id"], t["name"], t["properties"], {t["id"]: None}) if t and t["status"] != "rejected" else None


def singular(word: str) -> str:
    w = word.casefold()
    return w[:-3] + "y" if w.endswith("ies") else w.rstrip("s")


def named(conn: Connection, ws: str, word: str) -> Target | None:
    """The usable interface a person or an agent means by ``word``, singular or plural."""
    return next((_of_interface(r) for r in list_interfaces(conn, ws)
                 if r["problem"] is None and singular(r["name"]) == singular(word)), None)


# --------------------------------------------------------------------------- suggestions
_PARTY: list[tuple[str, Kind, set[str]]] = [
    ("email", "email", {"email"}), ("phone", "text", {"phone", "mobile", "telephone"}),
    ("address", "text", {"address"}), ("city", "text", {"city"}), ("state", "text", {"state"}),
    ("country", "text", {"country"}), ("taxId", "text", {"gstin", "gst", "pan", "vat"})]


def _words(name: str) -> set[str]:
    return set(re.findall(r"[a-z]+|\d+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower()))


def suggest(conn: Connection, ws: str) -> dict | None:
    """A ``Party`` interface, when two or more types hold a name and a way to reach or identify someone."""
    if any(r["name"] == "Party" for r in list_interfaces(conn, ws)):
        return None
    types = G._type_map(conn, ws)
    if any(t["name"].casefold() == "party" for t in types.values()):
        return None
    found: dict[str, dict[str, str]] = {}
    for t in types.values():
        if t["status"] == "rejected":
            continue
        props = [p for p in t["properties"] if p["name"] != t["key_property"]]
        name = next((p["name"] for p in props if (p["name"] == t["title_property"] or p["name"] == "name")
                     and fits("text", p.get("type"))), None)
        if name is None:
            continue
        have = {}
        for label, kind, hints in _PARTY:
            p = next((p for p in props if _words(p["name"]) & hints
                      and fits(kind, p.get("type"))), None)
            if p:
                have[label] = p["name"]
        if have.keys() & {"email", "phone", "address", "taxId"}:
            found[t["id"]] = {"name": name, **have}
    shared = [(n, k) for n, k, _ in _PARTY if sum(n in m for m in found.values()) >= 2]
    if len(found) < 2 or not shared:
        return None
    return InterfaceDefinition(
        name="Party", description="A person or company you deal with.",
        properties=[InterfaceProperty(name="name", required=True), *(InterfaceProperty(name=n, type=k) for n, k in shared)],
        implementations=[Implementation(object_type_id=tid, properties={k: v for k, v in m.items() if k == "name" or k in dict(shared)})
                         for tid, m in found.items()]).model_dump(mode="json")
