"""Which objects one member may see, such as a salesperson and the customers in their region.

An owner gives a member a list of object types, and for each type either all of it or the objects whose
property has one of the chosen values. A type that is not on the list is not shown, so a new file or a
new type stays closed until the owner adds it.

A limited member only reads: every workspace route is closed to them unless it is in ``OPEN``, and those
routes ask ``Rows`` which objects to return. Owners cannot be limited this way.

A security label on a whole kind of record (``labels.py``) works the same way for everyone who does not hold it, owners it keeps out
and agents included: they get what is left of the types, and only these routes.
"""
from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import labels
from .lists import element

CLOSED = "You see part of this workspace, and this page is not available for that. Ask a workspace owner"
MAX_VALUES = 200
OBJ = T.objects.c
L = T.member_limits.c

_WS = "/api/dg/workspaces/{ws}"
OPEN = {("GET", _WS + p) for p in ("", "/measures", "/objects", "/objects/{oid}", "/objects/{oid}/timeline", "/objects/{oid}/attachments/{aid}", "/objects/{oid}/attachments/{aid}/picture", "/labels/mine", "/work/mine",
                                    "/graph", "/graph/neighbors/{oid}", "/dashboards", "/dashboards/{board}")} | {
    ("POST", _WS + p) for p in ("/labels/{lid}/open", "/labels/{lid}/close",  # to say why they need what a label covers
                                "/work/choose",
                                "/explore")}


class Rows:
    """The objects one reader may see. ``limited`` is False for someone who sees them all."""

    def __init__(self, sees: list[dict] | None = None, by_label: bool = False, whole: bool = False):
        self.limited, self.sees = sees is not None, sees or []
        self.by_label = by_label  # a label closes a kind of record to them
        self.whole = whole  # and nothing else limits them, so of the other kinds they see every record

    @property
    def types(self) -> set[str]:
        """The object types they see something of."""
        return {s["object_type_id"] for s in self.sees}

    @classmethod
    def load(cls, conn: Connection, ws: str, user_id: str | None, role: str | None) -> Rows:
        """Without ``user_id``, as for an agent, no label is held."""
        own = None if role == "owner" or user_id is None else conn.execute(
            sa.select(L.sees).where(L.workspace_id == ws, L.user_id == user_id)).scalar()
        left = labels.open_types(conn, ws, user_id, role or "viewer")
        if left is None:
            return cls(own)
        return cls([s for s in own if s["object_type_id"] in left] if own is not None else [
            {"object_type_id": t, "property": None, "values": []} for t in sorted(left)], True, own is None)

    def where(self) -> Any:
        """The condition an object must meet."""
        if not self.limited:
            return sa.true()
        return sa.and_(OBJ.status == "active", sa.or_(sa.false(), *(_one(s) for s in self.sees)))

    def among(self, conn: Connection, ws: str, ids: set[str]) -> set[str]:
        """Those of ``ids`` that may be seen."""
        if not self.limited:
            return ids
        listed, seen = sorted(ids), set()
        for i in range(0, len(listed), 500):
            seen |= set(conn.execute(sa.select(OBJ.id).where(
                OBJ.workspace_id == ws, OBJ.id.in_(listed[i:i + 500]), self.where())).scalars())
        return seen


def _text(prop: str) -> Any:
    """A property's value as text, the same way for the choices an owner gets and for the check."""
    return sa.cast(OBJ.properties[prop].as_string(), sa.String)


def _one(s: dict) -> Any:
    own = OBJ.object_type_id == s["object_type_id"]
    return sa.and_(own, _text(s["property"]).in_(s["values"])) if s["property"] else own


def values_of(conn: Connection, ws: str, type_id: str, prop: str, among: Rows | None = None) -> list[dict]:
    """The values a property has now, the most common first."""
    value = _text(prop).label("value")
    n = sa.func.count().label("n")
    rows = conn.execute(sa.select(value, n).where(
        OBJ.workspace_id == ws, OBJ.status == "active", OBJ.object_type_id == type_id, _text(prop).is_not(None),
        *([among.where()] if among else []))
        .group_by(value).order_by(n.desc(), value).limit(MAX_VALUES))
    return [{"value": r.value, "count": r.n} for r in rows]


def save(conn: Connection, ws: str, user_id: str, sees: list[dict] | None) -> None:
    """Set what a member sees. ``None`` lifts the limit, and an empty list shows them nothing."""
    m = T.memberships.c
    role = conn.execute(sa.select(m.role).where(m.workspace_id == ws, m.user_id == user_id)).scalar()
    if role is None:
        raise LookupError("That person is not a member of this workspace")
    if role == "owner" and sees is not None:
        raise ValueError("An owner sees everything. Change their role first")
    check(conn, ws, sees or [])
    conn.execute(T.member_limits.delete().where(L.workspace_id == ws, L.user_id == user_id))
    if sees is not None:
        conn.execute(T.member_limits.insert().values(workspace_id=ws, user_id=user_id, sees=sees, created_at=T.now()))


def check(conn: Connection, ws: str, sees: list[dict]) -> None:
    """Refuse a limit that names something that does not exist."""
    t = T.object_types.c
    types = {r.id: r for r in conn.execute(sa.select(t.id, t.name, t.properties).where(t.workspace_id == ws))}
    for s in sees:
        kind = types.get(s["object_type_id"])
        if kind is None:
            raise ValueError("That object type does not exist")
        if s["property"] is None and s["values"]:
            raise ValueError(f"Choose the property of {kind.name} that has these values")
        if s["property"] is not None and s["property"] not in {p["name"] for p in kind.properties}:
            raise ValueError(f"{kind.name} has no property {s['property']}")
        if s["property"] is not None and any(p["name"] == s["property"] and element(p.get("type")) for p in kind.properties):
            raise ValueError(f"{s['property']} of {kind.name} holds a list, so it cannot decide what somebody sees")
        if s["property"] is not None and not s["values"]:
            raise ValueError(f"Choose at least one value of {s['property']}")
    if len({s["object_type_id"] for s in sees}) < len(sees):
        raise ValueError("Each object type can be on the list once")


def of_members(conn: Connection, ws: str) -> dict[str, list[dict]]:
    return {r.user_id: r.sees for r in conn.execute(sa.select(L.user_id, L.sees).where(L.workspace_id == ws))}


def renamed(conn: Connection, ws: str, type_id: str, old: str, new: str) -> None:
    def after(sees: list[dict]) -> list[dict]:
        return [{**s, "property": new} if (s["object_type_id"], s["property"]) == (type_id, old) else s for s in sees]
    g = T.member_groups
    for r in conn.execute(sa.select(g.c.id, g.c.sees).where(g.c.workspace_id == ws)).all():
        if after(r.sees) != r.sees:
            conn.execute(g.update().where(g.c.id == r.id).values(sees=after(r.sees)))
    for uid, sees in of_members(conn, ws).items():
        if after(sees) != sees:
            conn.execute(T.member_limits.update().where(L.workspace_id == ws, L.user_id == uid).values(sees=after(sees)))
