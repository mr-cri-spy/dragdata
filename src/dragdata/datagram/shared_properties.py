"""Shared properties: one property that several object types have.

``startDate`` of Employee and of Contractor mean the same. A shared property gives them one name, one description, one
kind of value, one way to show it and one answer to who may see it, which are then changed in one place. The values stay with each object.

The property has the shared name on every type that uses it. A type that called it something else is renamed when it
joins, and everything that used the old name follows (``renames.py``). A type that is taken off keeps the property, its
name and its limits, so nothing that was hidden is shown because of it.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import formats
from . import graphops as G
from .actions import ActionError, PropName, _Strict
from .auth import ROLES, membership
from .combine import changed
from .interfaces import _FITS, Kind, _one_at_a_time
from .pipeline import _record_ontology_change
from .renames import rename_property
from .visibility import limit, no_title

S, V, ON = T.shared_properties, T.property_visibility.c, T.label_properties.c
MAX_PER_WORKSPACE = 200
Pair = tuple[str, str]  # an object type and one of its properties


class Use(_Strict):
    object_type_id: str = Field(max_length=40)
    property: PropName  # what the type calls it now


class SharedProperty(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    was: str | None = Field(default=None, max_length=80)  # the shared property that gets this name, when it is renamed
    type: Kind = "text"
    description: str = Field(default="", max_length=1000)
    used_by: list[Use] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def _shape(self) -> SharedProperty:
        if len({u.object_type_id for u in self.used_by}) != len(self.used_by):
            raise ValueError("An object type is listed twice")
        return self


def stored(d: SharedProperty) -> dict:
    return {"name": d.name, "type": d.type, "description": d.description.strip(), "used_by": [u.object_type_id for u in d.used_by]}


def _rows(conn: Connection, ws: str) -> list[Any]:
    return list(conn.execute(sa.select(S).where(S.c.workspace_id == ws).order_by(sa.func.lower(S.c.name), S.c.id)).all())


def _named(rows: list[Any], name: str) -> Any:
    return next((r for r in rows if r.name.casefold() == name.casefold()), None)


def now(conn: Connection, ws: str, body: Any) -> dict | None:
    """How the one that ``body`` is about is defined."""
    r = _named(_rows(conn, ws), getattr(body, "was", None) or body.name)
    return r.definition if r else None


# --------------------------------------------------------------------------- who shares what
def listed(conn: Connection, ws: str) -> list[dict]:
    types, out = G._type_map(conn, ws), []
    for r in _rows(conn, ws):
        d = r.definition
        why = [p for tid in d["used_by"] if (p := _unfit(types.get(tid), d["name"], d["type"]))]
        out.append({"id": r.id, **d, "problem": why[0] if why else None})
    return out


def _unfit(t: dict | None, name: str, kind: str) -> str | None:
    if t is None or t["status"] == "rejected":
        return f"{t['name'] if t else 'An object type'} is no longer in the ontology"
    p = next((p for p in t["properties"] if p["name"] == name), None)
    if p is None:
        return f"{t['name']} has no property {name}"
    if p.get("type") not in _FITS.get(kind, {p.get("type")}):
        return f"{name} is a {kind}, but {name} of {t['name']} is a {p.get('type')}"
    return None


def types_with(conn: Connection, ws: str, type_id: str, prop: str) -> list[str]:
    """The ids of the types that share this property of ``type_id``. Empty when it is not shared."""
    return next((r.definition["used_by"] for r in _rows(conn, ws) if r.name == prop and type_id in r.definition["used_by"]), [])


def refuse_alone(conn: Connection, ws: str, type_id: str, prop: str) -> None:
    """A shared property is renamed for every type at once, or not at all."""
    if same := types_with(conn, ws, type_id, prop):
        types = G._type_map(conn, ws)
        names = " and ".join(types[t]["name"] for t in same if t in types)
        raise ActionError(f"{prop} is a shared property of {names}. Rename it under Shared properties, or take the type off it first", 409)


# --------------------------------------------------------------------------- who may see it
def hide(conn: Connection, ws: str, type_id: str, prop: str, visible_to: str) -> list[str]:
    """Set who sees a property, on every type that shares it. Returns the names of the other types."""
    _one_at_a_time(conn, ws)  # or a type that joins at the same moment is missed
    types = G._type_map(conn, ws)
    others = [t for t in types_with(conn, ws, type_id, prop) if t != type_id and t in types
              and any(p["name"] == prop for p in types[t]["properties"])]
    for tid in (type_id, *others):
        limit(conn, ws, tid, prop, visible_to)
    return [types[t]["name"] for t in others]


def with_shared(conn: Connection, ws: str, label_id: str | None, pairs: list[Pair]) -> list[Pair]:
    """What a security label is put on, with the same property of the other types that share it."""
    _one_at_a_time(conn, ws)
    had = {(t, p) for t, p in conn.execute(sa.select(ON.object_type_id, ON.property).where(ON.label_id == label_id))} if label_id else set()
    types, out = G._type_map(conn, ws), dict.fromkeys(pairs)
    for d in listed(conn, ws):
        group = [(t, d["name"]) for t in d["used_by"] if t in types and any(p["name"] == d["name"] for p in types[t]["properties"])]
        missing = [x for x in group if x not in out]
        if missing and len(missing) < len(group):
            if gone := [t for t, p in missing if (t, p) in had]:  # taken off one type: say what that means instead of putting it back
                raise ValueError(f"{d['name']} is shared, so the label cannot be taken off {types[gone[0]]['name']} alone. "
                                 "Take it off every type that shares it, or take the type off the shared property first")
            out.update(dict.fromkeys(missing))
    return list(out)


def _protect(conn: Connection, ws: str, name: str, types: list[dict], owner: bool) -> None:
    """Give the property the same limit and labels on each type: the strictest of the limits, and every label."""
    ids = [t["id"] for t in types]
    limits = dict(conn.execute(sa.select(V.object_type_id, V.visible_to).where(V.object_type_id.in_(ids), V.property == name)).all())
    labels: dict[str, set[str]] = defaultdict(set)
    for lid, tid in conn.execute(sa.select(ON.label_id, ON.object_type_id).where(ON.object_type_id.in_(ids), ON.property == name)):
        labels[tid].add(lid)
    strictest = max((limits.get(i, "viewer") for i in ids), key=lambda r: ROLES[r])
    every = set().union(*labels.values())
    behind = [t for t in types if limits.get(t["id"], "viewer") != strictest or labels[t["id"]] != every]
    if not behind:
        return
    if not owner:
        raise ActionError(f"Not everyone may see {name} on each of these types. An owner has to share it, "
                          "because it is then limited on all of them", 403)
    for t in behind:
        if every and name in (t["key_property"], t["title_property"], "name"):
            raise ActionError(f"{name} names each {t['name']} everywhere, including on the graph, so it cannot have the label it has elsewhere")
        try:
            limit(conn, ws, t["id"], name, strictest)
        except ValueError as exc:
            raise ActionError(f"{t['name']}: {exc}") from exc
        former = [w["name"] for p in t["properties"] if p["name"] == name for w in p.get("was") or ()]
        have = {tuple(r) for r in conn.execute(sa.select(ON.label_id, ON.property).where(ON.object_type_id == t["id"]))}
        rows = [{"label_id": lid, "object_type_id": t["id"], "property": p} for lid in sorted(every)
                for p in dict.fromkeys([name, *former]) if (lid, p) not in have]
        if rows:
            conn.execute(T.label_properties.insert(), rows)
            no_title(conn, t["id"], name)
    changed(conn, ws)  # tables that were made with these values, as when an owner sets a limit


# --------------------------------------------------------------------------- definitions
def save(conn: Connection, ws: str, d: SharedProperty, user: dict) -> dict:
    """Returns its id, how many objects got the name and what was updated with them."""
    _one_at_a_time(conn, ws)
    rows, types = _rows(conn, ws), G._type_map(conn, ws)
    old, taken = _named(rows, d.was or d.name), _named(rows, d.name)
    if d.was and old is None:
        raise ActionError(f"There is no shared property {d.was}", 404)
    if taken and taken is not old:
        raise ActionError(f"There is already a shared property {taken.name}", 409)
    if old is None and len(rows) >= MAX_PER_WORKSPACE:
        raise ActionError(f"A workspace can keep {MAX_PER_WORKSPACE} of them. Delete one first", 409)
    objects, updated = 0, []
    for u in d.used_by:
        t = types.get(u.object_type_id)
        if problem := _unfit(t, u.property, d.type):
            raise ActionError(problem, 404 if t is None else 422)
        if other := next((r for r in rows if r is not old and r.name == u.property and u.object_type_id in r.definition["used_by"]), None):
            raise ActionError(f"{u.property} of {types[u.object_type_id]['name']} already belongs to the shared property {other.name}", 409)
        if u.property != d.name:
            done = rename_property(conn, ws, u.object_type_id, u.property, d.name, user["email"])
            objects, updated = objects + done["objects"], [*updated, *done["updated"]]
    types = G._type_map(conn, ws)  # with the new names
    _protect(conn, ws, d.name, [types[u.object_type_id] for u in d.used_by], membership(conn, ws, user) == "owner")
    formats.share(conn, ws, d.name, [u.object_type_id for u in d.used_by],
                  [t for t in old.definition["used_by"] if t in {u.object_type_id for u in d.used_by}] if old else [])
    values = {"name": d.name, "definition": stored(d), "updated_at": T.now()}
    if old:
        conn.execute(S.update().where(S.c.id == old.id).values(**values))
    else:
        conn.execute(S.insert().values(id=(sid := T.new_id("sp")), workspace_id=ws, created_at=T.now(), **values))
    _record_ontology_change(conn, ws, {"op": f"{'update' if old else 'create'}_shared_property", "name": d.name,
                                       "types": [types[u.object_type_id]["name"] for u in d.used_by]}, actor=user["email"])
    return {"id": old.id if old else sid, "objects": objects, "updated": list(dict.fromkeys(updated))}


def delete(conn: Connection, ws: str, name: str, user: dict) -> None:
    """Each type keeps the property, its name and who may see it."""
    _one_at_a_time(conn, ws)
    r = _named(_rows(conn, ws), name)
    if r is None:
        raise ActionError("There is no such shared property", 404)
    conn.execute(S.delete().where(S.c.id == r.id))
    _record_ontology_change(conn, ws, {"op": "delete_shared_property", "name": r.name}, actor=user["email"])


def described(conn: Connection, ws: str) -> dict[Pair, str]:
    """What each shared property means, for whoever reads the types."""
    return {(tid, d["name"]): d["description"] for d in listed(conn, ws) for tid in d["used_by"]}
