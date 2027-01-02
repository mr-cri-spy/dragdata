"""Links that carry their own details: a customer bought a product, through an order line that says how many and when.

Such a link is not stored for each pair. It is read through the records in between, over the two links that these
already have, so it is never out of step with them: a new line, a changed amount or an undone import shows at once.
Every record in between gives one pair, and its properties are the details of the link.
"""
from __future__ import annotations

from typing import Any, NamedTuple

import sqlalchemy as sa
from pydantic import Field, field_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from .actions import ActionError, _Strict
from .pipeline import _record_ontology_change
from .row_limits import Rows
from .visibility import View

D = T.detailed_links
MAX_PER_WORKSPACE = 50
SHOWN, COLUMNS = 100, 8  # pairs on the page of a record, and details of each


class DetailedLink(_Strict):
    name: str = Field(max_length=80)
    through: str = Field(max_length=40)  # the type of the records in between
    from_link: str = Field(max_length=40)  # the link between those and the type it starts from
    to_link: str = Field(max_length=40)

    @field_validator("name")
    @classmethod
    def _named(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("give it a name")
        return v


class Way(NamedTuple):
    """One direction of it. An ``own`` says at which end of a link the record in between is."""
    id: str
    name: str
    back: bool
    through: str
    near: str  # the link to the type this starts from
    near_own: str
    far: str
    far_own: str
    from_type: str
    to_type: str


def _end(lt: dict, through: str) -> tuple[str, str]:
    """At which end the record in between is, and the type at the other one."""
    return ("source", lt["target_type_id"]) if lt["source_type_id"] == through else ("target", lt["source_type_id"])


def _why_not(types: dict[str, dict], links: dict[str, dict], through: str, from_link: str, to_link: str) -> str | None:
    t = types.get(through)
    if t is None or t["status"] == "rejected":
        return "The type of the records in between is not there"
    if from_link == to_link:
        return "It needs two different links"
    for lid in (from_link, to_link):
        lt = links.get(lid)
        if lt is None or lt["status"] == "rejected":
            return "One of its links is not there"
        ends = [lt["source_type_id"], lt["target_type_id"]]
        if through not in ends:
            return f"{lt['name']} does not lead to {t['name']}"
        if ends[0] == ends[1]:
            return f"{lt['name']} joins two records of the same type, so its ends cannot be told apart"
        other = types.get(_end(lt, through)[1])
        if other is None or other["status"] == "rejected":
            return "One of the types it joins is not there"
    return None


def listed(conn: Connection, ws: str) -> list[dict]:
    types, links = G._type_map(conn, ws), G._link_type_map(conn, ws)
    out = []
    for r in conn.execute(sa.select(D).where(D.c.workspace_id == ws).order_by(sa.func.lower(D.c.name), D.c.id)).mappings():
        d = {k: r[k] for k in ("id", "name", "through", "from_link", "to_link")}
        problem = _why_not(types, links, d["through"], d["from_link"], d["to_link"])
        ends = {} if problem else {k: _end(links[d[at]], d["through"])[1] for k, at in (("from_type", "from_link"), ("to_type", "to_link"))}
        out.append({**d, "from_type": None, "to_type": None, **ends, "problem": problem})
    return out


def ways(conn: Connection, ws: str, type_id: str | None = None) -> list[Way]:
    """Both directions of each one that works, or only those that start at ``type_id``."""
    links, out = G._link_type_map(conn, ws), []
    for d in listed(conn, ws):
        if d["problem"]:
            continue
        a, b = ((d[k], *_end(links[d[k]], d["through"])) for k in ("from_link", "to_link"))
        out += [Way(d["id"], d["name"], back, d["through"], x[0], x[1], y[0], y[1], x[2], y[2]) for back, x, y in ((False, a, b), (True, b, a))]
    return [w for w in out if type_id in (None, w.from_type)]


def now(conn: Connection, ws: str, name: str) -> dict | None:
    """How the one with this name is defined."""
    return next(({k: r[k] for k in ("name", "through", "from_link", "to_link")} for r in conn.execute(
        sa.select(D).where(D.c.workspace_id == ws)).mappings() if r["name"].casefold() == name.casefold()), None)


def _lock(conn: Connection, ws: str) -> None:
    from . import interfaces as I  # it builds on much of what builds on this
    I._one_at_a_time(conn, ws)


def save(conn: Connection, ws: str, body: DetailedLink, user: dict) -> str:
    _lock(conn, ws)
    if why := _why_not(G._type_map(conn, ws), G._link_type_map(conn, ws), body.through, body.from_link, body.to_link):
        raise ActionError(why)
    have = conn.execute(sa.select(D.c.id, D.c.name).where(D.c.workspace_id == ws)).all()
    same = next((r.id for r in have if r.name.casefold() == body.name.casefold()), None)
    if same:
        conn.execute(D.update().where(D.c.id == same).values(**body.model_dump()))
    elif len(have) >= MAX_PER_WORKSPACE:
        raise ActionError(f"A workspace can keep {MAX_PER_WORKSPACE} of them. Delete one first", 409)
    else:
        same = T.new_id("dl")
        conn.execute(D.insert().values(id=same, workspace_id=ws, created_at=T.now(), **body.model_dump()))
    _record_ontology_change(conn, ws, {"op": "save_detailed_link", **body.model_dump()}, actor=user["email"])
    return same


def delete(conn: Connection, ws: str, name: str, user: dict) -> None:
    _lock(conn, ws)
    row = next((r for r in conn.execute(sa.select(D.c.id, D.c.name).where(D.c.workspace_id == ws)) if r.name.casefold() == name.casefold()), None)
    if row is None:
        raise ActionError("There is no such link", 404)
    conn.execute(D.delete().where(D.c.id == row.id))
    _record_ontology_change(conn, ws, {"op": "delete_detailed_link", "name": row.name}, actor=user["email"])


def _hop(conn: Connection, ws: str, lt: str, own: str, at: set[str]) -> list[tuple[str, str]]:
    """The active links of one type that touch ``at`` at the end ``own``: that end, and the other one."""
    k, every, out = T.links.c, sorted(at), []
    a, b = (k.source_id, k.target_id) if own == "source" else (k.target_id, k.source_id)
    for i in range(0, len(every), 500):
        out += [(r[0], r[1]) for r in conn.execute(sa.select(a, b).join(T.objects, T.objects.c.id == b).where(
            k.workspace_id == ws, k.link_type_id == lt, k.status == "active", T.objects.c.status == "active", a.in_(every[i:i + 500])))]
    return out


def on_object(conn: Connection, ws: str, oid: str, type_id: str, view: View, rows: Rows) -> list[dict]:
    """What one record is linked to in this way, with the details that this reader may see."""
    types, links, out = G._type_map(conn, ws), G._link_type_map(conn, ws), []
    for w in ways(conn, ws, type_id):
        between = rows.among(conn, ws, {m for _, m in _hop(conn, ws, w.near, "target" if w.near_own == "source" else "source", {oid})})
        pairs = _hop(conn, ws, w.far, w.far_own, between)
        seen = rows.among(conn, ws, {o for _, o in pairs})
        pairs = [p for p in pairs if p[1] in seen]
        if not pairs:
            continue
        o = T.objects.c
        found = {}
        ids = sorted({i for p in pairs for i in p})
        for i in range(0, len(ids), 500):
            found |= {r.id: r for r in conn.execute(sa.select(o.id, o.title, o.object_type_id, o.properties).where(o.id.in_(ids[i:i + 500])))}
        pairs.sort(key=lambda p: ((found[p[1]].title or "").casefold(), p[1], p[0]))
        shown = pairs[:SHOWN]
        t = types[w.through]
        # Not what only says which records it joins: the page names those already.
        plain = {t["key_property"], *((links[x]["via_property"] or "").removeprefix("values:") for x, own in ((w.near, w.near_own), (w.far, w.far_own)) if own == "source")}
        values = {m: view.props(w.through, found[m].properties) for m, _ in shown}
        columns = [p["name"] for p in t["properties"] if p["name"] not in plain and not view.hides(w.through, p["name"])
                   and any(v.get(p["name"]) not in (None, "") for v in values.values())][:COLUMNS]
        out.append({"id": w.id, "name": w.name, "back": w.back, "through": t["name"], "type": types[w.to_type]["name"], "total": len(pairs), "columns": columns,
                    "items": [{"other": {"id": x, "title": found[x].title}, "record": {"id": m, "title": found[m].title},
                               "values": [values[m].get(c) for c in columns]} for m, x in shown]})
    return out


def in_words(conn: Connection, ws: str) -> list[dict[str, Any]]:
    """As an agent reads them."""
    types, links = G._type_map(conn, ws), G._link_type_map(conn, ws)
    return [{"name": d["name"], "from": types[d["from_type"]]["name"], "to": types[d["to_type"]]["name"], "details_on": types[d["through"]]["name"],
             "links": [links[d["from_link"]]["name"], links[d["to_link"]]["name"]]} for d in listed(conn, ws) if not d["problem"]]
