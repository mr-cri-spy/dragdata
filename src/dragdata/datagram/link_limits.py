"""How many records a link may join: an invoice has one customer, a customer has many invoices.

Files are never refused for breaking a limit, because the file may be right and the limit wrong. The
records that break one are listed for a person instead. A link made by hand or by an action is refused.
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from .pipeline import _record_ontology_change

LISTED, NAMED = 100, 10  # records shown, and links named for each
SIDES = ("one_target", "one_source")  # each source has at most one target, and the other way round


def _ends(side: str) -> tuple[sa.Column, sa.Column]:
    """The end that is limited, and the end it may have only one of."""
    lk = T.links.c
    return (lk.source_id, lk.target_id) if side == "one_target" else (lk.target_id, lk.source_id)


def limits(conn: Connection, ws: str) -> dict[str, dict[str, bool]]:
    c = T.link_limits.c
    return {r.link_type_id: {s: getattr(r, s) for s in SIDES}
            for r in conn.execute(sa.select(T.link_limits).where(c.workspace_id == ws))}


def in_words(conn: Connection, ws: str) -> dict[str, str]:
    """The limits as an agent reads them."""
    types, links = G._type_map(conn, ws), G._link_type_map(conn, ws)
    out = {}
    for lid, held in limits(conn, ws).items():
        source, target = (types[links[lid][k]]["name"] for k in ("source_type_id", "target_type_id"))
        out[lid] = "; ".join([f"each {source} links to at most one {target}"] * held["one_target"]
                             + [f"each {target} is linked from at most one {source}"] * held["one_source"])
    return out


def set_limit(conn: Connection, ws: str, link_type_id: str, one_target: bool, one_source: bool, user: dict) -> None:
    from . import interfaces as I  # it builds on this module
    I._one_at_a_time(conn, ws)  # so that no interface comes to rely on a limit while it is taken away
    lt = conn.execute(sa.select(T.link_types).where(T.link_types.c.workspace_id == ws, T.link_types.c.id == link_type_id)
                      .with_for_update()).mappings().first()
    if lt is None:
        raise LookupError("Link type not found")
    new = {"one_target": one_target, "one_source": one_source}
    if limits(conn, ws).get(link_type_id, dict.fromkeys(SIDES, False)) == new:
        return
    if why := I.limit_needed(conn, ws, link_type_id, new):
        raise I.ActionError(why, 409)
    c = T.link_limits
    conn.execute(c.delete().where(c.c.link_type_id == link_type_id))
    if one_target or one_source:
        conn.execute(c.insert().values(id=T.new_id("lim"), workspace_id=ws, link_type_id=link_type_id, created_at=T.now(), **new))
    _record_ontology_change(conn, ws, {"op": "limit_link", "name": lt["name"], **new}, actor=user["email"])


def summary(conn: Connection, ws: str) -> dict[str, dict]:
    """For each link type: its limits, the most links one record has at each end, and how many records break a limit."""
    lk, held = T.links.c, limits(conn, ws)
    out: dict[str, dict] = {}
    for side in SIDES:
        mine, _ = _ends(side)
        per = sa.select(lk.link_type_id, sa.func.count().label("n")).where(
            lk.workspace_id == ws, lk.status == "active").group_by(lk.link_type_id, mine).subquery()
        for r in conn.execute(sa.select(per.c.link_type_id, sa.func.max(per.c.n).label("most"), sa.func.sum(
                sa.case((per.c.n > 1, 1), else_=0)).label("several")).group_by(per.c.link_type_id)):
            item = out.setdefault(r.link_type_id, {"over_limit": 0})
            item["most_targets" if side == "one_target" else "most_sources"] = r.most
            if held.get(r.link_type_id, {}).get(side):
                item["over_limit"] += int(r.several)
    empty = {"most_targets": 0, "most_sources": 0, "over_limit": 0}
    return {i: {**dict.fromkeys(SIDES, False), **held.get(i, {}), **empty, **out.get(i, {})} for i in {*held, *out}}


def over(conn: Connection, ws: str, link_type_id: str) -> dict:
    """The records that have more links than the limit allows, those with the most first."""
    if link_type_id not in G._link_type_map(conn, ws):
        raise LookupError("Link type not found")
    lk, held, o = T.links.c, limits(conn, ws).get(link_type_id, {}), T.objects.c
    worst, total = [], 0
    for side in SIDES:
        if not held.get(side):
            continue
        mine, other = _ends(side)
        n = sa.func.count().label("n")
        q = sa.select(mine.label("id"), n).where(lk.workspace_id == ws, lk.link_type_id == link_type_id,
                                                 lk.status == "active").group_by(mine).having(n > 1)
        total += conn.execute(sa.select(sa.func.count()).select_from(q.subquery())).scalar_one()
        worst += [(-r.n, side, r.id) for r in conn.execute(q.order_by(n.desc(), mine).limit(LISTED))]
    items = []
    for less, side, oid in sorted(worst)[:LISTED]:
        mine, other = _ends(side)
        linked = conn.execute(sa.select(o.id, o.title).join(T.links, other == o.id).where(
            lk.link_type_id == link_type_id, lk.status == "active", mine == oid).order_by(o.title, o.id).limit(NAMED))
        title = conn.execute(sa.select(o.title).where(o.id == oid)).scalar()
        items.append({"side": side, "id": oid, "title": title, "count": -less, "linked": [dict(x) for x in linked.mappings()]})
    return {"total": total, "items": items}


def problem(conn: Connection, ws: str, link_type_id: str, source_id: str | None, target_id: str | None) -> str | None:
    """Why one more link would break a limit, or ``None``. Leave out an end that does not exist yet.

    Both objects must be locked, so that two people cannot each add the one link that is allowed."""
    held = limits(conn, ws).get(link_type_id, {})
    lk, o = T.links.c, T.objects.c
    for side, here in (("one_target", source_id), ("one_source", target_id)):
        if not held.get(side) or here is None:
            continue
        mine, other = _ends(side)
        found = conn.execute(sa.select(o.title).join(T.links, other == o.id).where(
            lk.workspace_id == ws, lk.link_type_id == link_type_id, lk.status == "active", mine == here).limit(1)).first()
        if found:
            lt = G._link_type_map(conn, ws)[link_type_id]
            title = conn.execute(sa.select(o.title).where(o.id == here)).scalar()
            return f"{title} is already linked to {found.title}, and may have only one “{lt['name']}” link"
    return None
