"""Interfaces: one shape that several object types share.

A ``Party`` interface can have a name, a phone and a city, and say which property of Customer and
of Supplier holds each one. Search, metrics, rules, the ask box and agents can then use Party
instead of naming every type. An interface stores no values. It only says where to read them, so
every number still leads to the same objects and source rows, and hidden properties stay hidden.

An interface can extend others. ``Buyer`` over ``Party`` has every property of Party and its own, and
Party covers every type that Buyer covers. Only what a person wrote is stored; ``_resolve`` adds the rest.
"""
from __future__ import annotations

import re
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from .actions import ActionError, PropName, _Strict
from .pipeline import _record_ontology_change
from .visibility import View

Kind = Literal["text", "integer", "decimal", "date", "datetime", "boolean", "email"]
_FITS = {"decimal": {"integer", "decimal"}, "integer": {"integer"}, "date": {"date", "datetime"},
         "datetime": {"date", "datetime"}, "boolean": {"boolean"}, "email": {"email"}}


class InterfaceProperty(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    type: Kind = "text"
    required: bool = False


class Implementation(_Strict):
    object_type_id: str = Field(max_length=40)
    properties: dict[str, PropName]  # interface property -> property of this type


class InterfaceDefinition(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9]{1,59}$")
    description: str = Field(default="", max_length=1000)
    extends: list[str] = Field(default_factory=list, max_length=5)  # ids of other interfaces
    properties: list[InterfaceProperty] = Field(max_length=30)
    implementations: list[Implementation] = Field(max_length=50)  # none, when others that extend it cover the types

    @model_validator(mode="after")
    def _shape(self) -> InterfaceDefinition:
        names = {p.name for p in self.properties}
        if not names and not self.extends:
            raise ValueError("Add at least one property")
        if len({n.casefold() for n in names}) != len(self.properties):
            raise ValueError("Two properties have the same name")
        if len({i.object_type_id for i in self.implementations}) != len(self.implementations):
            raise ValueError("An object type is listed twice")
        for i in self.implementations:
            if (extra := set(i.properties) - names) and not self.extends:  # else checked with the inherited ones
                raise ValueError(f"{sorted(extra)[0]!r} is not a property of this interface")
        return self


def _problem(shape: dict, types: dict[str, dict]) -> str | None:
    """Why the interface cannot be used as written, for example after a property was renamed."""
    if shape["clash"]:
        why, tid = shape["clash"]
        return why.replace("{type}", types[tid]["name"] if tid in types else "An object type")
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
            elif kinds[mine] not in _FITS.get(p["type"], {kinds[mine]}):
                return f"{p['name']} is a {p['type']}, but {mine} of {t['name']} is a {kinds[mine]}"
    return None


# --------------------------------------------------------------------------- interfaces that extend others
def _resolve(rows: dict[str, dict]) -> dict[str, dict]:
    """Each interface with what it inherits: properties from those it extends, types from those that extend it.

    ``clash`` says why the parts do not fit together, and about which type."""
    clash: dict[str, tuple[str, str]] = {}

    def properties(iid: str, below: tuple[str, ...] = ()) -> list[dict]:
        d, found = rows[iid], {}
        for up in d.get("extends", []):
            if up not in rows:
                clash.setdefault(iid, ("An interface it extends was deleted", ""))
                continue
            if up == iid or up in below:
                clash.setdefault(iid, (f"{d['name']} and {rows[up]['name']} extend each other", ""))
                continue
            for p in properties(up, (*below, iid)):
                have = found.setdefault(p["name"], {**p, "source": p.get("source") or rows[up]["name"]})
                if have["type"] != p["type"]:
                    clash.setdefault(iid, (f"{p['name']} is a {have['type']} in {have['source']} and a {p['type']} in {rows[up]['name']}", ""))
                have["required"] = have["required"] or p["required"]
        taken = {n.casefold(): p["source"] for n, p in found.items()}
        for p in d["properties"]:
            if p["name"].casefold() in taken:
                clash.setdefault(iid, (f"{p['name']} already comes from {taken[p['name'].casefold()]}", ""))
            found.setdefault(p["name"], dict(p))
        return list(found.values())

    shapes = {iid: {"properties": properties(iid)} for iid in rows}

    def cover(iid: str, above: tuple[str, ...] = ()) -> dict[str, tuple[str, dict]]:
        """Type id -> (the interface that lists it, its properties under this interface's names)."""
        names = {p["name"] for p in shapes[iid]["properties"]}
        # A name that is no longer inherited is passed over, so a property can be taken off the one above.
        found = {i["object_type_id"]: (rows[iid]["name"], {k: v for k, v in i["properties"].items() if k in names})
                 for i in rows[iid]["implementations"]}
        for low, d in rows.items():
            if iid not in d.get("extends", []) or low == iid or low in above:
                continue
            for tid, (where, m) in cover(low, (*above, iid)).items():
                mine = {k: v for k, v in m.items() if k in names}
                if found.setdefault(tid, (where, mine))[1] != mine:
                    clash.setdefault(iid, (f"{{type}} is matched differently in {found[tid][0]} and {where}. "
                                             "List it in only one of them", tid))
        return found

    for iid, shape in shapes.items():
        shape["implementations"] = [{"object_type_id": tid, "properties": m, **({} if where == rows[iid]["name"] else {"source": where})}
                                    for tid, (where, m) in cover(iid).items()]
    return {iid: {**shape, "clash": clash.get(iid)} for iid, shape in shapes.items()}


def _rows(conn: Connection, ws: str) -> dict[str, Any]:
    i = T.interfaces
    return {r.id: r for r in conn.execute(sa.select(i).where(i.c.workspace_id == ws).order_by(i.c.name))}


# --------------------------------------------------------------------------- definitions
def save(conn: Connection, ws: str, d: InterfaceDefinition, user: dict) -> str:
    types, i, rows = G._type_map(conn, ws), T.interfaces, _rows(conn, ws)
    if any(t["name"].casefold() == d.name.casefold() for t in types.values()):
        raise ActionError(f"An object type is already called {d.name}", 409)
    if set(d.extends) - set(rows):
        raise ActionError("An interface it extends does not exist")
    old = next((r for r in rows.values() if r.name.casefold() == d.name.casefold()), None)
    iid = old.id if old else T.new_id("if")
    # Without the key when there is nothing to say, so an older DataGram can still read the definition.
    definition = d.model_dump(mode="json", exclude=set() if d.extends else {"extends"})
    now = {k: r.definition for k, r in rows.items()}
    before, after = _resolve(now), _resolve({**now, iid: definition})
    if iid in d.extends:
        raise ActionError("An interface cannot extend itself")
    if problem := _problem(after[iid], types):
        raise ActionError(problem)
    names = {p["name"] for p in after[iid]["properties"]}
    for x in d.implementations:
        if extra := set(x.properties) - names:
            raise ActionError(f"{sorted(extra)[0]!r} is not a property of this interface")
    if not after[iid]["implementations"]:
        raise ActionError("Choose at least one object type")
    if empty := [p.name for p in d.properties if not any(p.name in x["properties"] for x in after[iid]["implementations"])]:
        raise ActionError(f"No object type provides {empty[0]!r}")
    for other, shape in before.items():  # the ones that extend it, or that it extends, change with it
        gone = {p["name"] for p in shape["properties"]} - {p["name"] for p in after[other]["properties"]}
        for title, used in _users(conn, ws, other) if gone else ():
            if lost := gone & used:
                raise ActionError(f"{title!r} uses {sorted(lost)[0]}. Edit or delete it first", 409)
        if other != iid and (problem := _problem(after[other], types)) and not _problem(shape, types):
            raise ActionError(f"{rows[other].name} would stop working: {problem}", 409)
    values = {"name": d.name, "definition": definition, "updated_at": T.now()}
    if old:
        conn.execute(i.update().where(i.c.id == iid).values(version=old.version + 1, **values))
    else:
        conn.execute(i.insert().values(id=iid, workspace_id=ws, version=1, created_by=user["id"], created_at=T.now(), **values))
    _record_ontology_change(conn, ws, {"op": f"{'update' if old else 'create'}_interface", "name": d.name,
                                       "types": [types[x.object_type_id]["name"] for x in d.implementations]},
                            actor=user["email"])
    return iid


def delete(conn: Connection, ws: str, name: str, user: dict) -> None:
    i = T.interfaces
    row = conn.execute(sa.select(i).where(i.c.workspace_id == ws, i.c.name == name)).first()
    if row is None:
        raise ActionError("Interface not found", 404)
    if used := _users(conn, ws, row.id):
        raise ActionError(f"{used[0][0]!r} uses {name}. Delete it first", 409)
    if low := next((r.name for r in _rows(conn, ws).values() if row.id in r.definition.get("extends", [])), None):
        raise ActionError(f"{low} extends {name}. Edit or delete it first", 409)
    conn.execute(i.delete().where(i.c.id == row.id))
    _record_ontology_change(conn, ws, {"op": "delete_interface", "name": name}, actor=user["email"])


def _users(conn: Connection, ws: str, iid: str) -> list[tuple[str, set[str]]]:
    """Each metric, rule and action that uses the interface, with the shared properties it needs."""
    m, a = T.measures.c, T.action_types.c
    found = [(r.title, {r.definition.get("property"), r.definition.get("times"), r.definition.get("group_by"),
                       *(c.get("property") for c in r.definition.get("conditions", []))})
            for r in conn.execute(sa.select(m.title, m.definition).where(m.workspace_id == ws, m.object_type_id == iid))]
    for r in conn.execute(sa.select(a.title, a.definition).where(a.workspace_id == ws, a.status == "active")):
        d = r.definition
        if d["object_type_id"] == iid:
            found.append((r.title, {x.get("property") for x in (*d["checks"], *d["edits"]) if x.get("op") != "set_linked"}))
        elif any(p.get("object_type_id") == iid for p in d["parameters"]):
            found.append((r.title, set()))
    return found


def list_interfaces(conn: Connection, ws: str) -> list[dict]:
    """Every interface with all it covers. ``own`` holds the parts written on the interface itself."""
    types, rows = G._type_map(conn, ws), _rows(conn, ws)
    shapes = _resolve({k: r.definition for k, r in rows.items()})
    return [{**r.definition, "id": k, "version": r.version, "extends": r.definition.get("extends", []),
             "properties": shapes[k]["properties"], "implementations": shapes[k]["implementations"],
             "own": {part: r.definition[part] for part in ("properties", "implementations")},
             "problem": _problem(shapes[k], types)}
            for k, r in rows.items()]


# --------------------------------------------------------------------------- reading through one
class Target:
    """What a definition is about: one object type, or an interface over several."""

    def __init__(self, ident: str, name: str, properties: list[dict], maps: dict[str, dict[str, str] | None],
                 problem: str | None = None):
        self.id, self.name, self.properties, self.maps, self.problem = ident, name, properties, maps, problem

    @property
    def type_ids(self) -> list[str]:
        return list(self.maps)

    @property
    def is_interface(self) -> bool:
        return self.id not in self.maps

    def hides(self, view: View, prop: str) -> bool:
        """True if the reader may not see ``prop`` on any one of the types."""
        return any(view.hides(tid, prop if m is None else m.get(prop)) for tid, m in self.maps.items())

    def read(self, type_id: str, values: dict | None) -> dict[str, Any]:
        m = self.maps[type_id]
        values = values or {}
        return values if m is None else {k: values[v] for k, v in m.items() if v in values}


def _of_interface(row: dict) -> Target:
    return Target(row["id"], row["name"], row["properties"],
                  {i["object_type_id"]: i["properties"] for i in row["implementations"]}, row["problem"])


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
        name = next((p["name"] for p in props if p["name"] == t["title_property"] or p["name"] == "name"), None)
        if name is None:
            continue
        have = {}
        for label, kind, hints in _PARTY:
            p = next((p for p in props if _words(p["name"]) & hints
                      and p.get("type") in _FITS.get(kind, {p.get("type")})), None)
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
