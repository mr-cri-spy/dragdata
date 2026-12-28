"""Properties that belong together: the street, city and PIN code of one address.

A group has a name and two or more properties of a type, in an order. Each stays a property of its own, so a column fills it
in, a condition can ask for the city, and an owner can hide only the street. What the group adds is that its values are never
mixed from sources that disagree. If one file says "MG Road, Pune" and a later one only "Mumbai", the record holds Mumbai
without a street, because nobody ever said that there is an MG Road in Mumbai. Without a group, each value is the latest of
its own property. The value that is left out stays on record as evidence.

A group is kept in the entries of its properties, so it survives a rename and later files.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

import sqlalchemy as sa
from pydantic import Field, field_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import lists
from .actions import ActionError, PropName, _Strict
from .auth import membership
from .interfaces import _one_at_a_time
from .pipeline import _record_ontology_change, recompute_objects, what_counts
from .renames import FIXED
from .visibility import View

MAX_GROUPS = 50  # on one type


class PropertyGroup(_Strict):
    name: str = Field(min_length=1, max_length=80)
    properties: list[PropName] = Field(min_length=2, max_length=20)  # in the order they are shown
    # What the group had when the person opened it, or nothing for a new one. It is not part of the change, so it is not kept.
    was: list[PropName] | None = Field(default=None, max_length=20, exclude=True)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not (v := " ".join(v.split())):
            raise ValueError("Give the group a name")
        return v

    @field_validator("properties")
    @classmethod
    def _once(cls, v: list[str]) -> list[str]:
        if len(set(v)) != len(v):
            raise ValueError("A property is listed twice")
        return v


class Ungroup(_Strict):
    name: str = Field(min_length=1, max_length=200)
    was: list[PropName] | None = Field(default=None, max_length=20, exclude=True)  # as above


def of(properties: Iterable[Mapping]) -> dict[str, list[str]]:
    """The groups among the properties of a type: name -> its properties, in order."""
    found: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for p in properties:
        if g := p.get("group"):
            found[g["name"]].append((g["at"], p["name"]))
    return {name: [p for _, p in sorted(ps)] for name, ps in sorted(found.items(), key=lambda x: x[0].casefold())}


# --------------------------------------------------------------------------- which values belong to one another
def left_out(rows: Iterable[Mapping], properties: Iterable[str]) -> set[str]:
    """The ids of the values that do not go with the latest ones. ``rows`` are those of one record, oldest first.

    A source that repeats what is known adds to it. One that says something else starts again. What a person writes changes only
    that one property, as they saw the others: what was left out then stays out, though nothing contradicts it any more."""
    mine = set(properties)
    ours = [r for r in rows if r["property"] in mine]
    out = {i for r in ours if _by_hand(r) for i in _without(r)}
    every: dict[Any, list[Mapping]] = {}  # what each source said, in the order they first said something
    for r in ours:
        if r["value"] is not None and r["id"] not in out:
            every.setdefault(_source(r), []).append(r)
    now: dict[str, Any] = {}
    kept: dict[str, list[str]] = {}
    seen: set[str] = set()
    for rows_of in every.values():
        seen.update(r["id"] for r in rows_of)
        said = {r["property"]: r for r in rows_of}  # two columns can fill in one property, and the last one is shown
        by_hand = any(map(_by_hand, rows_of))
        if not by_hand and any(p in now and _same(now[p]) != _same(r["value"]) for p, r in said.items()):
            now, kept = {}, {}
        for p, r in said.items():
            kept[p] = [*(() if by_hand else kept.get(p, ())), *(x["id"] for x in rows_of if x["property"] == p)]
            now[p] = r["value"]
    # What was left out beside a value counts for the properties that are in the group now, not for one that has left it.
    return out & {r["id"] for r in ours} | seen - {i for ids in kept.values() for i in ids}


WITHOUT = "without"  # in the location of a value written by hand: the ids of the values that do not go with it


def _source(r: Mapping) -> Any:
    return r["record_id"] or r["file_id"] or r["id"]


def _by_hand(r: Mapping) -> bool:
    return r["record_id"] is None and r["file_id"] is None


def _without(r: Mapping) -> list[str]:
    at = r.get("location")
    at = json.loads(at) if isinstance(at, str) else at
    return at.get(WITHOUT, []) if isinstance(at, dict) else []


def _others(conn: Connection, ws: str, obj: Any, prop: str) -> tuple[list, list[str]]:
    """What counts for the group of a property of a record, oldest first, and the properties of that group."""
    defined = conn.execute(sa.select(T.object_types.c.properties).where(T.object_types.c.id == obj.object_type_id)).scalar() or []
    group = next((ps for ps in of(defined).values() if prop in ps), None)
    if group is None:
        return [], []
    return what_counts(conn, ws, sa.select(T.assertions).where(T.assertions.c.property.in_(group)), [obj.id], {})[0], group


def before_an_edit(conn: Connection, ws: str, obj: Any, prop: str) -> dict:
    """What to write down with a value that a person gives: which values of the group they did not see. Their edit ends the
    contradiction that kept those out, and without this they would come back."""
    rows, group = _others(conn, ws, obj, prop)
    out = left_out(rows, group)
    ids = sorted(r["id"] for r in rows if r["id"] in out and r["property"] != prop)
    return {WITHOUT: ids} if ids else {}


def before_a_choice(conn: Connection, ws: str, obj: Any, prop: str, value: Any, view: View) -> dict:
    """The same where a person says which of the values is right: the rest of a source that said another one stays out. So the
    choice is about the whole group, and somebody who may not see all of it cannot make it."""
    rows, group = _others(conn, ws, obj, prop)
    if any(view.hides(obj.object_type_id, p) for p in group):
        raise ActionError("This also decides about a property that you may not see, so somebody who may has to choose", 403)
    said: dict[Any, set[str]] = defaultdict(set)
    ids: set[str] = set()
    for r in rows:
        if r["property"] == prop:
            said[_source(r)].add(_same(r["value"]))
            ids.update(_without(r) if _by_hand(r) else ())
    ids |= {r["id"] for r in rows if r["property"] != prop and _source(r) in said and _same(value) not in said[_source(r)]}
    return {WITHOUT: sorted(ids)} if ids else {}


def _same(v: Any) -> str:
    """Two sources that differ only in capitals and spaces, or in the order of a list, say the same."""
    if isinstance(v, list):
        return json.dumps(sorted(map(_same, v)))
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(v.split()).casefold() if isinstance(v, str) else json.dumps(v, sort_keys=True, default=str)


# --------------------------------------------------------------------------- choosing them
def _type(conn: Connection, ws: str, type_id: str) -> dict:
    t = T.object_types
    row = conn.execute(sa.select(t).where(t.c.workspace_id == ws, t.c.id == type_id).with_for_update()).mappings().first()
    if row is None:
        raise ActionError("Object type not found", 404)
    if row["origin"] in FIXED:
        raise ActionError(f"DataGram fills in {row['name']} itself, so its properties are fixed", 409)
    return dict(row)


def _named(groups: dict[str, list[str]], name: str) -> str | None:
    return next((g for g in groups if g.casefold() == name.casefold()), None)


def save(conn: Connection, ws: str, type_id: str, d: PropertyGroup, user: dict) -> None:
    """Make a group, or change which properties the one of this name has."""
    _one_at_a_time(conn, ws)
    t = _type(conn, ws, type_id)
    groups = of(t["properties"])
    old = _named(groups, d.name)
    have = {p["name"] for p in t["properties"]}
    for p in d.properties:
        if p not in have:
            raise ActionError(f"{t['name']} has no property {p}", 404)
        if p in (t["key_property"], t["title_property"], "name"):
            raise ActionError(f"{p} says {'which' if p == t['key_property'] else 'what'} {t['name']} it is, so it cannot be in a group")
        if lists.fields(next(x.get("type") for x in t["properties"] if x["name"] == p)):
            raise ActionError(f"{p} holds groups of fields itself, so it cannot be in a group")
        if other := next((g for g, ps in groups.items() if p in ps and g != old), None):
            raise ActionError(f"{p} is already in the group {other}", 409)
    if old is None and len(groups) >= MAX_GROUPS:
        raise ActionError(f"At most {MAX_GROUPS} groups of a type")
    if old == d.name and groups[old] == d.properties:
        return
    _put(conn, ws, t, old, d.name, d.properties, user, {"op": "group_properties", "type": t["name"], "name": d.name, "properties": d.properties}, d.was)


def delete(conn: Connection, ws: str, type_id: str, name: str, user: dict, was: list[str] | None = None) -> None:
    """The properties stay, each with the latest of its own values."""
    _one_at_a_time(conn, ws)
    t = _type(conn, ws, type_id)
    if (old := _named(of(t["properties"]), name)) is None:
        raise ActionError(f"{t['name']} has no group {name}", 404)
    _put(conn, ws, t, old, old, [], user, {"op": "ungroup_properties", "type": t["name"], "name": old}, was)


def _put(conn: Connection, ws: str, t: dict, old: str | None, name: str, properties: list[str], user: dict, change: dict,
         was: list[str] | None = None) -> None:
    before = of(t["properties"]).get(old or "", [])
    view = View.load(conn, ws, membership(conn, ws, user) or "viewer", user["id"])
    if gone := next((p for p in (*before, *properties) if view.hides(t["id"], p)), None):  # it decides which value a record shows
        raise ActionError(f"You may not see {gone}, so an owner has to change its group", 403)
    if was is not None and was != before:
        raise ActionError(f"Someone changed the group {old or name} meanwhile. Open it again to see how it is now", 409)
    at = {p: i for i, p in enumerate(properties)}
    props = [{**{k: v for k, v in p.items() if k != "group" or p["name"] not in (*before, *at)},
              **({"group": {"name": name, "at": at[p["name"]]}} if p["name"] in at else {})} for p in t["properties"]]
    conn.execute(T.object_types.update().where(T.object_types.c.id == t["id"]).values(properties=props, version=t["version"] + 1, updated_at=T.now()))
    _record_ontology_change(conn, ws, change, actor=user["email"])
    if set(before) != set(properties):
        ids = set(conn.execute(sa.select(T.objects.c.id).where(T.objects.c.object_type_id == t["id"])).scalars())
        recompute_objects(conn, ws, ids, None, f"group {name} changed")


def now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    """How the group is, for a change that waits."""
    props = conn.execute(sa.select(T.object_types.c.properties).where(T.object_types.c.workspace_id == ws, T.object_types.c.id == at)).scalar()
    groups = of(props or [])
    old = _named(groups, body.name)
    return {"name": old, "properties": groups[old]} if old else None
