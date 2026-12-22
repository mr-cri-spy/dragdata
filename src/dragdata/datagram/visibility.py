"""Who may see a property.

An owner can limit a property, such as a phone number or a salary, to editors or to owners. A
``View`` is what one reader may see, and everything that returns object data goes through it.
Agents, external AI and webhooks always get the viewer's view, whoever set them up.

Two layers, so a forgotten endpoint fails closed: ``guard`` refuses any workspace route that is not
in ``CLEARED`` to a reader with something hidden, and the cleared routes apply the ``View``.
"""
from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

import sqlalchemy as sa
from fastapi import HTTPException, Request
from sqlalchemy.engine import Connection, Engine

from . import db as T
from .auth import ROLES, membership, user_from_request
from .duplicates import words

HIDDEN = "Part of this is hidden from your role. Ask a workspace owner"


class View:
    """What one reader may see in one workspace. Falsy when nothing is hidden from them."""

    def __init__(self, hidden: dict[str, set[str]] | None = None, columns: dict[str, set[str]] | None = None):
        self.hidden = hidden or {}  # object type id -> property names
        self.columns = columns or {}  # dataset id -> source columns that feed them

    def __bool__(self) -> bool:
        return bool(self.hidden)

    @classmethod
    def load(cls, conn: Connection, ws: str, role: str = "viewer") -> View:
        v = T.property_visibility.c
        hidden: dict[str, set[str]] = defaultdict(set)
        for tid, prop, visible_to in conn.execute(sa.select(v.object_type_id, v.property, v.visible_to).where(
                v.workspace_id == ws)):
            if ROLES[visible_to] > ROLES[role]:
                hidden[tid].add(prop)
        columns: dict[str, set[str]] = defaultdict(set)
        if hidden:
            m = T.mappings.c
            for did, tid, prop, column in conn.execute(sa.select(
                    m.dataset_id, m.object_type_id, m.property_name, m.source_column).where(
                    m.workspace_id == ws, m.object_type_id.in_(list(hidden)))):
                if prop in hidden.get(tid, ()):
                    columns[did].add(column)
        return cls(dict(hidden), dict(columns))

    # ------------------------------------------------------------------ objects
    def hides(self, type_id: str | None, prop: str | None) -> bool:
        return prop in self.hidden.get(type_id or "", ())

    def props(self, type_id: str, values: dict | None) -> dict:
        gone = self.hidden.get(type_id)
        return {k: v for k, v in (values or {}).items() if k not in gone} if gone else values or {}

    def conflicts(self, type_id: str, found: list | None) -> list:
        return [c for c in found or [] if not self.hides(type_id, c["property"])]

    def hits(self, conn: Connection, query: Any, q: str, limit: int | None = None) -> list:
        """The objects ``query`` finds, without those found only through a hidden value."""
        if not self:
            return list(conn.execute(query.limit(limit)))
        found = []
        for o in conn.execute(query):
            if self._finds(o, q):
                found.append(o)
                if len(found) == limit:
                    break
        return found

    def _finds(self, o: Any, q: str) -> bool:
        q = q.lower()
        return any(q in str(x).lower() for x in (o.title, o.key_value)) or \
            q in json.dumps(self.props(o.object_type_id, o.properties), default=str).lower()

    # ------------------------------------------------------------------ source tables
    def row(self, dataset_id: str | None, data: dict | None) -> dict:
        gone = self.columns.get(dataset_id or "")
        return {k: v for k, v in (data or {}).items() if k not in gone} if gone else data or {}

    def found_rows(self, conn: Connection, query: Any, q: str, limit: int) -> list[dict]:
        found = []
        for r in conn.execute(query if self else query.limit(limit)).mappings():
            data = self.row(r["dataset_id"], r["data"])
            if not self or q.lower() in json.dumps(data, default=str).lower():
                found.append({**r, "data": data})
                if len(found) == limit:
                    break
        return found

    def columns_of(self, dataset_id: str, columns: list | None) -> list:
        """The table's columns, with the hidden ones marked."""
        gone = self.columns.get(dataset_id, set())
        return [{"name": c["name"], "type": c.get("type"), "hidden": True} if c["name"] in gone else c
                for c in columns or []]

    # ------------------------------------------------------------------ actions and reviews
    def allows_run(self, type_id: str | None, run: dict, definition: dict | None) -> bool:
        """``run`` is an action run, or the payload of a review task about one object."""
        gone = self.hidden.get(type_id or "")
        if not gone:
            return True
        touched = {run.get("property"), (run.get("parameters") or {}).get("property")}
        touched |= {e.get("property") for part in ("effects", "edits") for e in run.get(part) or []}
        if definition:
            touched |= {e.get("property") for part in ("checks", "edits") for e in definition.get(part) or []}
        return not touched & gone

    def allows_task(self, conn: Connection, task: Any) -> bool:
        if not self:
            return True
        p = task["payload"] or {}
        o = T.objects.c
        type_id = conn.execute(sa.select(o.object_type_id).where(o.id == p.get("object_id"))).scalar()
        definition = conn.execute(sa.select(T.action_types.c.definition).where(
            T.action_types.c.workspace_id == task["workspace_id"], T.action_types.c.name == p["action"])).scalar() \
            if p.get("action") else None
        return self.allows_run(type_id, p, definition)

    def allows_effects(self, conn: Connection, run: dict) -> bool:
        return self.allows_task(conn, {"workspace_id": None, "payload": {
            "object_id": run["object_id"], "effects": run["effects"], "parameters": run["parameters"]}})

    def tasks(self, conn: Connection, rows: Any) -> list[dict]:
        """Review tasks this reader may see, each without what is hidden from them."""
        if not self:
            return [dict(r) for r in rows]
        out = []
        for r in rows:
            if not self.allows_task(conn, r):
                continue
            item = dict(r)
            if r["kind"] == "duplicate":
                item["payload"] = self.reasons(conn.execute(sa.select(T.objects.c.object_type_id).where(
                    T.objects.c.id == r["payload"]["object_ids"][0])).scalar(), r["payload"])
            out.append(item)
        return out

    def reasons(self, type_id: str | None, payload: dict) -> dict:
        """A duplicate suggestion without the reasons that compare hidden values."""
        gone = {" ".join(words(p)) for p in self.hidden.get(type_id or "", ())}
        if not gone:
            return payload

        def keep(text: str) -> bool:
            return not any(f" {g} " in f" {' '.join(words(text))} " for g in gone)
        return {**payload, "reasons": [r for r in payload.get("reasons", []) if keep(r)],
                "shared_properties": [s for s in payload.get("shared_properties", []) if keep(s)]}


EVERYTHING = View()


def limit(conn: Connection, ws: str, type_id: str, prop: str, visible_to: str) -> None:
    """Set the lowest role that sees ``prop``. Raises ``ValueError`` where hiding it would not work."""
    t = conn.execute(sa.select(T.object_types).where(T.object_types.c.workspace_id == ws,
                                                     T.object_types.c.id == type_id)).mappings().first()
    if t is None or prop not in {p["name"] for p in t["properties"]}:
        raise LookupError("Property not found")
    if visible_to != "viewer" and prop in (t["key_property"], t["title_property"], "name"):
        raise ValueError(f"{prop} names the object everywhere, including on the graph, so it cannot be hidden")
    v = T.property_visibility
    conn.execute(v.delete().where(v.c.object_type_id == type_id, v.c.property == prop))
    if visible_to == "viewer":
        return
    conn.execute(v.insert().values(id=T.new_id("vis"), workspace_id=ws, object_type_id=type_id, property=prop,
                                   visible_to=visible_to, created_at=T.now()))
    # An object without a name of its own may still carry this value as its title.
    o = T.objects
    for r in conn.execute(sa.select(o.c.id, o.c.title, o.c.key_value, o.c.properties).where(
            o.c.object_type_id == type_id)).all():
        value = (r.properties or {}).get(prop)
        if value not in (None, "") and str(value)[:400] == r.title and r.title != r.key_value:
            conn.execute(o.update().where(o.c.id == r.id).values(title=r.key_value))


def renamed(conn: Connection, type_id: str, old: str, new: str) -> None:
    """A renamed property stays hidden under both names, because history keeps the old one."""
    v = T.property_visibility
    row = conn.execute(sa.select(v).where(v.c.object_type_id == type_id, v.c.property == old)).mappings().first()
    if row is None or conn.execute(sa.select(v.c.id).where(v.c.object_type_id == type_id, v.c.property == new)).first():
        return
    conn.execute(v.insert().values({**row, "id": T.new_id("vis"), "property": new}))


# --------------------------------------------------------------------------- the gate
_WS = "/api/dg/workspaces/{ws}"
CLEARED = {
    # Nothing here returns a property value.
    *(("GET", _WS + p) for p in ("", "/members", "/overview", "/batches", "/files", "/files/{fid}", "/jobs", "/events",
                                 "/events/stream", "/merges", "/graph", "/graph/neighbors/{oid}", "/graph/path",
                                 "/graph/stats", "/actions", "/action-types", "/ontology",
                                 "/ontology/interfaces/suggestion")),
    *(("POST", _WS + p) for p in ("/batches", "/uploads", "/files/{fid}/finalize", "/files/{fid}/cancel",
                                  "/files/{fid}/retry", "/files/{fid}/reprocess", "/links", "/objects/{oid}/merge",
                                  "/merges/{mid}/undo", "/domain-packs/{pack}/import")),
    ("DELETE", _WS + "/measures/{name}"),
    ("PUT", _WS + "/ontology/interfaces"),
    ("DELETE", _WS + "/ontology/interfaces/{name}"),
    # These apply the View.
    *(("GET", _WS + p) for p in ("/files/{fid}/download", "/datasets", "/datasets/{did}", "/datasets/{did}/rows",
                                 "/datasets/{did}/export.csv",
                                 "/objects", "/objects/{oid}", "/objects/{oid}/lineage", "/reviews", "/search", "/audit",
                                 "/action-runs", "/measures", "/measures/suggestions", "/measures/{name}")),
    *(("POST", _WS + p) for p in ("/ask", "/objects/{oid}/properties", "/reviews/{rid}/resolve",
                                  "/action-types/{name}/runs", "/action-runs/{rid}/undo")),
    ("PUT", _WS + "/measures"),
}


def guard(engine: Engine):
    """Router dependency: a route nobody cleared is closed to readers with hidden properties."""
    def check(request: Request) -> None:
        ws = request.path_params.get("ws")
        route = request.scope.get("route")
        if not ws or (request.method, getattr(route, "path", "")) in CLEARED:
            return
        user = user_from_request(engine, request)
        with engine.connect() as conn:
            role = membership(conn, ws, user)
            if role is None or role == "owner":
                return  # the endpoint answers 404 to strangers, and owners see everything
            view = View.load(conn, ws, role)
            if view and "/cashflow/" in route.path:
                from .cashflow_ontology import TYPE_DEFS
                from .pipeline import type_id_for
                # These pages show CashFlow's own fields, not other columns a customer may have.
                if not any(view.hides(type_id_for(ws, c), p[0]) for c, d in TYPE_DEFS.items() for p in d["properties"]):
                    return
        if view:
            raise HTTPException(403, HIDDEN)
    return check
