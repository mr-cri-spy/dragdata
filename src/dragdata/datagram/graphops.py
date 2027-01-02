"""Read models and governed actions over the persistent graph.

Every query is scoped by ``workspace_id`` first; callers pass a workspace they have already
authorized. NetworkX is used for path finding on a bounded projection loaded from SQL.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict, deque
from datetime import datetime
from typing import Any

import networkx as nx
import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from . import link_history, value_links
from . import valid_time as V
from .pipeline import _h, jsonable, mark_of, recompute_objects
from .row_limits import Rows
from .visibility import View

MAX_GRAPH_NODES = 600
ALL_ROWS = Rows()


def _type_map(conn: Connection, ws: str) -> dict[str, dict]:
    return {r["id"]: dict(r) for r in conn.execute(
        sa.select(T.object_types).where(T.object_types.c.workspace_id == ws)).mappings()}


def _link_type_map(conn: Connection, ws: str) -> dict[str, dict]:
    return {r["id"]: dict(r) for r in conn.execute(
        sa.select(T.link_types).where(T.link_types.c.workspace_id == ws)).mappings()}


def node_view(o, types: dict) -> dict:
    t = types.get(o.object_type_id, {})
    return {"id": o.id, "type_id": o.object_type_id, "type": t.get("name", "Object"), "title": o.title,
            "key": o.key_value, "stub": bool(o.is_stub), "conflicts": len(o.conflicts or []),
            "sources": o.source_count, "status": o.status}


def edge_view(lk, ltypes: dict) -> dict:
    lt = ltypes.get(lk.link_type_id, {})
    return {"id": lk.id, "source": lk.source_id, "target": lk.target_id, "type_id": lk.link_type_id,
            "label": lt.get("via_property") or lt.get("name"), "name": lt.get("name"), "evidence": len(lk.evidence or [])}


def _links_as_of(conn: Connection, ws: str, as_of: datetime) -> dict[str, tuple[str, str, bool]]:
    """Endpoints and visibility that merges changed since ``as_of``: link id -> (source, target, active).

    Merges and their undos are replayed backwards from now, so a link shows the objects it joined then.
    """
    events = []
    for m in conn.execute(sa.select(T.merges).where(T.merges.c.workspace_id == ws, sa.or_(
            T.merges.c.created_at > as_of, T.merges.c.undone_at > as_of))):
        if T.aware(m.created_at) > as_of:
            events.append((T.aware(m.created_at), "merge", m))
        if m.undone_at and T.aware(m.undone_at) > as_of:
            events.append((T.aware(m.undone_at), "undo", m))
    out: dict[str, tuple[str, str, bool]] = {}
    for _, kind, m in sorted(events, key=lambda e: e[0], reverse=True):
        for lk in m.undo.get("moved_links", []):
            s, t = lk["source"], lk["target"]
            if kind == "undo":  # still merged before the undo
                s, t = (m.survivor_id if x == m.merged_id else x for x in (s, t))
            out[lk["id"]] = (s, t, True)
        disabled = m.undo.get("disabled_links", [])
        for i in range(0, len(disabled), 500):
            for lk in conn.execute(sa.select(T.links).where(T.links.c.id.in_(disabled[i:i + 500]))):
                s, t, _active = out.get(lk.id, (lk.source_id, lk.target_id, True))
                out[lk.id] = (s, t, kind == "merge")
    return out


def _titles_as_of(conn: Connection, rows, types: dict, as_of: datetime) -> dict[str, str]:
    """Titles from the latest version at ``as_of``, for objects that changed since."""
    ids = [r.id for r in rows]
    v = T.object_versions
    changed = set(conn.execute(sa.select(v.c.object_id).where(v.c.object_id.in_(ids), v.c.created_at > as_of)).scalars())
    then = {r.object_id: r.properties for r in conn.execute(sa.select(v.c.object_id, v.c.properties).where(
        v.c.object_id.in_(changed), v.c.created_at <= as_of).order_by(v.c.version))}
    titles = {}
    for r in rows:
        if r.id in changed:
            props = then.get(r.id, {})
            tp = types.get(r.object_type_id, {}).get("title_property")
            titles[r.id] = str(props.get(tp) or props.get("name") or r.key_value or r.title)
    return titles


def graph_view(conn: Connection, ws: str, type_ids: list[str] | None, limit: int, as_of: datetime | None,
               true_on: str | None = None, seen: Rows = ALL_ROWS) -> dict:
    """The graph now, or as DataGram knew it at ``as_of`` (system time).

    Merges, manual links and property edits made later are rolled back. Files deleted since then
    are gone for good, so their objects cannot be shown. ``true_on`` instead shows today's objects with
    the links that were true on that day. Someone who sees only some objects gets those, as they are now.
    """
    types = _type_map(conn, ws)
    ltypes = _link_type_map(conn, ws)
    q = sa.select(T.objects).where(T.objects.c.workspace_id == ws)
    if seen.limited:
        q = q.where(seen.where())
    if type_ids:
        q = q.where(T.objects.c.object_type_id.in_(type_ids))
    if as_of:
        as_of = T.aware(as_of)
        merged_then = sa.select(T.merges.c.merged_id).where(
            T.merges.c.workspace_id == ws, T.merges.c.created_at <= as_of,
            sa.or_(T.merges.c.undone_at.is_(None), T.merges.c.undone_at > as_of))
        q = q.where(T.objects.c.created_at <= as_of,
                    sa.or_(T.objects.c.status.in_(("active", "merged")),
                           sa.and_(T.objects.c.status.in_(("retired", "deleted")), T.objects.c.updated_at > as_of)),
                    T.objects.c.id.not_in(merged_then))
    else:
        q = q.where(T.objects.c.status == "active")
    total = conn.execute(sa.select(sa.func.count()).select_from(q.subquery())).scalar()
    limit = min(limit, MAX_GRAPH_NODES)
    # Prefer well-connected, non-stub objects so the first view is meaningful.
    counted = [T.links.c.workspace_id == ws]
    if seen.limited:  # the order must not tell of links to other objects
        theirs = sa.select(T.objects.c.id).where(T.objects.c.workspace_id == ws, seen.where())
        counted += [T.links.c.status == "active", T.links.c.source_id.in_(theirs), T.links.c.target_id.in_(theirs)]
    deg = (sa.select(T.links.c.source_id.label("oid")).where(*counted)
           .union_all(sa.select(T.links.c.target_id.label("oid")).where(*counted))).subquery()
    degree = sa.select(deg.c.oid, sa.func.count().label("d")).group_by(deg.c.oid).subquery()
    rows = conn.execute(q.add_columns(sa.func.coalesce(degree.c.d, 0).label("deg"))
                        .outerjoin(degree, degree.c.oid == T.objects.c.id)
                        .order_by(sa.desc("deg"), T.objects.c.created_at).limit(limit)).all()
    ids = {r.id for r in rows}
    nodes = [node_view(r, types) for r in rows]
    lq = sa.select(T.links).where(T.links.c.workspace_id == ws)
    inside = sa.and_(T.links.c.source_id.in_(ids), T.links.c.target_id.in_(ids))
    if not ids:
        edges = []
    elif as_of:
        titles = _titles_as_of(conn, rows, types, as_of)
        nodes = [{**n, "title": titles.get(n["id"], n["title"]), "status": "active"} for n in nodes]
        moved = _links_as_of(conn, ws, as_of)
        lq = lq.where(T.links.c.created_at <= as_of)
        live = sa.or_(T.links.c.status == "active", sa.and_(T.links.c.status.in_(("removed", "cut", "dormant", "ended")), T.links.c.updated_at > as_of))
        edges = [edge_view(e, ltypes) for e in conn.execute(lq.where(live, inside)) if e.id not in moved]
        moved_ids = list(moved)
        for i in range(0, len(moved_ids), 500):
            for e in conn.execute(lq.where(T.links.c.id.in_(moved_ids[i:i + 500]))):
                s, t, active = moved[e.id]
                if active and s in ids and t in ids:
                    edges.append({**edge_view(e, ltypes), "source": s, "target": t})
    elif true_on:
        found = conn.execute(lq.where(T.links.c.status.in_(("active", "ended")), inside)).all()
        at = V.standing(conn, V.records_of(found), true_on)
        edges = [edge_view(e, ltypes) for e in found if V.link_state(e.evidence, at) != "ended"]
    else:
        edges = [edge_view(e, ltypes) for e in conn.execute(lq.where(T.links.c.status == "active", inside))]
    return {"nodes": nodes, "edges": edges,
            "total_objects": total, "truncated": total > len(rows),
            "types": [{"id": t["id"], "name": t["name"]} for t in types.values() if not seen.limited or t["id"] in seen.types]}


def neighbors(conn: Connection, ws: str, oid: str, depth: int = 1, limit: int = 200, rows: Rows = ALL_ROWS) -> dict:
    types = _type_map(conn, ws)
    ltypes = _link_type_map(conn, ws)
    seen = {oid}
    frontier = {oid}
    edges: dict[str, object] = {}
    for _ in range(max(1, min(depth, 3))):
        if not frontier or len(seen) >= limit:
            break
        # What they do not see is left out before the limit, and never walked through.
        theirs = sa.select(T.objects.c.id).where(T.objects.c.workspace_id == ws, rows.where())
        found = conn.execute(sa.select(T.links).where(
            T.links.c.workspace_id == ws, T.links.c.status == "active",
            sa.or_(T.links.c.source_id.in_(frontier), T.links.c.target_id.in_(frontier)),
            *([T.links.c.source_id.in_(theirs), T.links.c.target_id.in_(theirs)] if rows.limited else [])).limit(limit * 2)).all()
        nxt = set()
        for e in found:
            edges[e.id] = e
            for end in (e.source_id, e.target_id):
                if end not in seen and len(seen) < limit:
                    seen.add(end)
                    nxt.add(end)
        frontier = nxt
    objs = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id.in_(seen))).all()
    present = {o.id for o in objs}
    return {"center": oid, "nodes": [node_view(o, types) for o in objs],
            "edges": [edge_view(e, ltypes) for e in edges.values() if e.source_id in present and e.target_id in present]}


def shortest_path(conn: Connection, ws: str, src: str, dst: str, view: View, max_edges: int = 50000) -> dict:
    g = nx.Graph()
    for e in conn.execute(sa.select(T.links.c.id, T.links.c.source_id, T.links.c.target_id)
                          .where(T.links.c.workspace_id == ws, T.links.c.status == "active").limit(max_edges)):
        g.add_edge(e.source_id, e.target_id, id=e.id)
    if src not in g or dst not in g:
        return {"found": False, "nodes": [], "edges": []}
    try:
        path = nx.shortest_path(g, src, dst)
    except nx.NetworkXNoPath:
        return {"found": False, "nodes": [], "edges": []}
    types = _type_map(conn, ws)
    ltypes = _link_type_map(conn, ws)
    objs = {o.id: o for o in conn.execute(sa.select(T.objects).where(T.objects.c.id.in_(path)))}
    edge_ids = [g.edges[a, b]["id"] for a, b in zip(path, path[1:])]
    edges = {e.id: e for e in conn.execute(sa.select(T.links).where(T.links.c.id.in_(edge_ids)))}
    nodes = [node_view(objs[p], types) for p in path]
    hops = [edges[i] for i in edge_ids]
    return {"found": True, "nodes": nodes, "edges": [edge_view(e, ltypes) for e in hops],
            "steps": explain_hops(conn, ws, nodes, hops, ltypes, view)}


def _where(loc: dict | None) -> str:
    loc = loc or {}
    parts = []
    if loc.get("sheet"):
        parts.append(f"sheet {loc['sheet']}")
    if loc.get("table") is not None:
        parts.append(f"table {loc['table']}")
    if loc.get("page") is not None:
        parts.append(f"page {loc['page']}")
    if loc.get("row") is not None:
        parts.append(f"row {loc['row']}")
    if loc.get("line") is not None:
        parts.append(f"line {loc['line']}")
    if loc.get("path"):
        parts.append(f"at {loc['path']}")
    if loc.get("paragraph") is not None:
        parts.append(f"paragraph {loc['paragraph']}")
    return ", ".join(parts)


def explain_hops(conn: Connection, ws: str, nodes: list[dict], hops: list, ltypes: dict, view: View) -> list[dict]:
    """Why each hop of a path exists, in plain words, from the link's stored evidence.

    Deterministic: no model is involved, so the explanation is exactly what the data says."""
    file_ids = {ev.get("file_id") for lk in hops for ev in (lk.evidence or []) if ev.get("file_id")}
    names = dict(conn.execute(sa.select(T.files.c.id, T.files.c.filename)
                              .where(T.files.c.workspace_id == ws, T.files.c.id.in_(file_ids))).all()) if file_ids else {}
    by_id = {n["id"]: n for n in nodes}
    steps = []
    for a, lk in zip(nodes, hops):
        b = by_id.get(lk.target_id if lk.source_id == a["id"] else lk.source_id, {})
        src, tgt = by_id.get(lk.source_id, {}), by_id.get(lk.target_id, {})
        lt = ltypes.get(lk.link_type_id, {})
        proofs = []
        for ev in view.proof(lk.evidence)[:3]:
            fname = names.get(ev.get("file_id")) or (ev.get("location") or {}).get("file") or "an uploaded file"
            where = _where(ev.get("location"))
            if ev.get("matched"):
                text = f"{fname}{' (' + where + ')' if where else ''} mentions \u201c{ev['matched']}\u201d"
            else:
                col = ev.get("column")
                text = (f"{fname}{', ' + where if where else ''}: the {col} column of {src.get('title', 'this record')}"
                        f" points to {tgt.get('title') or tgt.get('key') or 'it'}") if col else f"{fname} {where}".strip()
            proofs.append({"file": fname, "where": where, "column": ev.get("column"), "matched": ev.get("matched"),
                           "snippet": (ev.get("snippet") or "")[:240] or None, "text": text})
        steps.append({"from": a.get("title"), "to": b.get("title"), "link": lt.get("name") or lt.get("via_property"),
                      "evidence_count": len(lk.evidence or []), "proofs": proofs})
    return steps


def graph_stats(conn: Connection, ws: str) -> dict:
    types = _type_map(conn, ws)
    by_type = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count())
                                .where(T.objects.c.workspace_id == ws, T.objects.c.status == "active")
                                .group_by(T.objects.c.object_type_id)).all())
    ltypes = _link_type_map(conn, ws)
    by_link = dict(conn.execute(sa.select(T.links.c.link_type_id, sa.func.count())
                                .where(T.links.c.workspace_id == ws, T.links.c.status == "active")
                                .group_by(T.links.c.link_type_id)).all())
    stubs = conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(
        T.objects.c.workspace_id == ws, T.objects.c.is_stub.is_(True), T.objects.c.status == "active")).scalar()
    return {"objects_by_type": [{"type_id": k, "type": types.get(k, {}).get("name"), "count": v} for k, v in by_type.items()],
            "links_by_type": [{"link_type_id": k, "name": ltypes.get(k, {}).get("name"), "count": v} for k, v in by_link.items()],
            "objects": sum(by_type.values()), "links": sum(by_link.values()), "stubs": stubs}


def object_detail(conn: Connection, ws: str, oid: str, view: View, rows: Rows = ALL_ROWS) -> dict | None:
    o = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == oid, rows.where())).first()
    if o is None:
        return None
    types = _type_map(conn, ws)
    ltypes = _link_type_map(conn, ws)
    links = conn.execute(sa.select(T.links).where(T.links.c.workspace_id == ws, T.links.c.status == "active",
                                                  sa.or_(T.links.c.source_id == oid, T.links.c.target_id == oid))
                         .limit(500)).all()
    other_ids = {lk.target_id if lk.source_id == oid else lk.source_id for lk in links}
    if rows.limited:
        other_ids = rows.among(conn, ws, other_ids)
        links = [lk for lk in links if (lk.target_id if lk.source_id == oid else lk.source_id) in other_ids]
    others = {r.id: r for r in conn.execute(sa.select(T.objects).where(T.objects.c.id.in_(other_ids)))} if other_ids else {}
    files = {r.id: dict(r) for r in conn.execute(sa.select(T.files.c.id, T.files.c.filename, T.files.c.format,
                                                           T.files.c.created_at, T.files.c.status)
                                                 .where(T.files.c.workspace_id == ws)).mappings()}
    made = set(conn.execute(sa.select(T.made_files.c.file_id).where(T.made_files.c.workspace_id == ws)).scalars())
    assertions = conn.execute(sa.select(T.assertions).where(T.assertions.c.object_id == oid)
                              .order_by(T.assertions.c.created_at.desc()).limit(2000)).mappings().all()
    by_prop: dict[str, list] = defaultdict(list)
    source_files = Counter()
    for a in assertions:
        if view.hides(o.object_type_id, a["property"]):
            continue
        f = files.get(a["file_id"], {})
        if a["active"]:
            source_files[a["file_id"]] += 1
        if len(by_prop[a["property"]]) < 25:
            by_prop[a["property"]].append({
                "value": a["value"], "file_id": a["file_id"], "filename": f.get("filename"),
                "location": a["location"], "column": a["source_column"], "transform": a["transform"],
                "record_id": a["record_id"], "combined": a["file_id"] in made, "active": a["active"], "asserted_at": a["created_at"]})
    versions = conn.execute(sa.select(T.object_versions).where(T.object_versions.c.object_id == oid)
                            .order_by(T.object_versions.c.version.desc()).limit(50)).mappings().all()
    merged_from = conn.execute(sa.select(T.objects.c.id, T.objects.c.title, T.objects.c.key_value)
                               .where(T.objects.c.merged_into == oid)).mappings().all()
    merges = conn.execute(sa.select(T.merges).where(T.merges.c.workspace_id == ws, T.merges.c.undone_at.is_(None),
                                                    sa.or_(T.merges.c.survivor_id == oid, T.merges.c.merged_id == oid))).mappings().all()
    t = types.get(o.object_type_id, {})
    return {
        "object": {**node_view(o, types), "properties": view.props(o.object_type_id, o.properties),
                   "conflicts": view.conflicts(o.object_type_id, o.conflicts),
                   "hidden_properties": sorted(view.hidden.get(o.object_type_id, ())),
                   "version": o.version, "created_at": o.created_at, "updated_at": o.updated_at,
                   "merged_into": o.merged_into, "key_property": t.get("key_property"),
                   "title_property": t.get("title_property")},
        "type": {"id": t.get("id"), "name": t.get("name"), "properties": view.described(o.object_type_id, t.get("properties", []))},
        "links": [{"id": lk.id, "direction": "out" if lk.source_id == oid else "in",
                   "link_type": ltypes.get(lk.link_type_id, {}).get("name"),
                   "via": ltypes.get(lk.link_type_id, {}).get("via_property"),
                   "other": node_view(others[lk.target_id if lk.source_id == oid else lk.source_id], types)
                   if (lk.target_id if lk.source_id == oid else lk.source_id) in others else None,
                   "evidence": _proof(view.proof(lk.evidence), rows)} for lk in links],
        "property_sources": by_prop,
        "source_files": [{**files[f], "assertions": n} for f, n in source_files.most_common() if f in files],
        "versions": [{**v, "properties": view.props(o.object_type_id, v["properties"]),
                      "changed": view.props(o.object_type_id, v["changed"])} for v in versions if not rows.limited],
        # An undone merge leaves another object's name and values in the history, so a limited member gets none of it.
        "merged_from": [dict(m) for m in merged_from if not rows.limited],
        "merges": [dict(m) for m in merges if not rows.limited],
    }


def _proof(evidence: list, rows: Rows) -> list[dict]:
    """A link's evidence. Text quoted from a document can name anyone, so a limited member gets none of it."""
    return [{k: v for k, v in e.items() if not rows.limited or k not in ("snippet", "matched")} for e in evidence[:5]]


def lineage(conn: Connection, ws: str, oid: str, prop: str | None, view: View) -> dict:
    """File -> source location -> extracted record -> mapping -> property -> object -> links."""
    detail = object_detail(conn, ws, oid, view)
    if detail is None:
        return {}
    q = sa.select(T.assertions).where(T.assertions.c.object_id == oid)
    if prop:
        q = q.where(T.assertions.c.property == prop)
    rows = conn.execute(q.order_by(T.assertions.c.created_at).limit(400)).mappings().all()
    rec_ids = {r["record_id"] for r in rows if r["record_id"]}
    recs = {r["id"]: dict(r) for r in conn.execute(sa.select(
        T.records.c.id, T.records.c.dataset_id, T.records.c.row_number, T.records.c.location, T.records.c.data)
        .where(T.records.c.id.in_(rec_ids))).mappings()} if rec_ids else {}
    ds_ids = {r["dataset_id"] for r in recs.values()}
    dss = {r["id"]: dict(r) for r in conn.execute(sa.select(T.datasets.c.id, T.datasets.c.name)
                                                  .where(T.datasets.c.id.in_(ds_ids))).mappings()} if ds_ids else {}
    files = {r["id"]: dict(r) for r in conn.execute(sa.select(T.files.c.id, T.files.c.filename, T.files.c.sha256,
                                                              T.files.c.created_at, T.files.c.status)
                                                    .where(T.files.c.workspace_id == ws)).mappings()}
    maps = conn.execute(sa.select(T.mappings).where(T.mappings.c.dataset_id.in_(ds_ids))).mappings().all() if ds_ids else []
    map_by = {(m["dataset_id"], m["source_column"]): dict(m) for m in maps}
    chains = []
    type_id = detail["object"]["type_id"]
    for a in rows:
        if view.hides(type_id, a["property"]):
            continue
        rec = recs.get(a["record_id"])
        ds = dss.get(rec["dataset_id"]) if rec else None
        m = map_by.get((rec["dataset_id"], a["source_column"])) if rec else None
        chains.append({
            "property": a["property"], "value": a["value"], "active": a["active"],
            "file": files.get(a["file_id"]), "location": a["location"],
            "record": {"id": rec["id"], "row_number": rec["row_number"], "raw": view.row(rec["dataset_id"], rec["data"])} if rec else None,
            "dataset": ds,
            "mapping": {"column": m["source_column"], "kind": m["kind"], "transform": m["transform"],
                        "rationale": m["rationale"], "status": m["status"]} if m else
            {"column": a["source_column"], "transform": a["transform"], "kind": "document" if not rec else None},
            "asserted_at": a["created_at"]})
    dependents = [lk for lk in detail["links"]]
    return {"object": detail["object"], "chains": chains, "dependents": dependents}


# ---------------------------------------------------------------------------
# Governed actions: merge / unmerge
# ---------------------------------------------------------------------------

def replaced_soon(conn: Connection, o: Any) -> str | None:
    """Why nobody may change this record by hand: what identifies its type was chosen since, so it goes once its file is read again."""
    if not str(o.key_value or "").startswith("row:"):
        return None
    ot = T.object_types.c  # held, so that nobody chooses it between this look and the change
    if conn.dialect.name == "sqlite":  # which passes over the lock below
        T.hold(conn, T.object_types, ot.id == o.object_type_id)
    t = conn.execute(sa.select(ot.name, ot.key_property, ot.properties).where(ot.id == o.object_type_id).with_for_update(key_share=True, read=True)).one()
    if not any(p.get("identifies") and p["name"] == t.key_property for p in t.properties):
        return None
    return f"Each {t.name} is identified by its {t.key_property} now, and this one was read before that. Choose Reprocess for its file on the Uploads page first"


def merge_objects(conn: Connection, ws: str, survivor: str, merged: str, actor: str,
                  review_task_id: str | None = None, together: bool = False) -> dict:
    """Merge the second object into the first. ``together`` is for one of many (see ``merging``): the caller works the survivors
    out once at the end, and where the other one says something else, that is no question for a person."""
    if survivor == merged:
        raise ValueError("Cannot merge an object into itself")
    a = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == survivor)).first()
    b = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == merged)).first()
    if a is None or b is None:
        raise LookupError("Object not found")
    if a.status != "active" or b.status != "active":
        raise ValueError("Both objects must be active")
    if a.object_type_id != b.object_type_id:
        raise ValueError("Only objects of the same type can be merged")
    if why := replaced_soon(conn, a) or replaced_soon(conn, b):
        raise ValueError(why)
    moved_assertions = list(conn.execute(sa.select(T.assertions.c.id).where(T.assertions.c.object_id == merged)).scalars())
    # A link removed by an undo stays removed: it neither moves nor hides a live duplicate.
    removed = sa.and_(T.links.c.status == "removed", sa.or_(T.links.c.source_id == survivor, T.links.c.target_id == survivor))
    link_history.changing(conn, removed, going=True)
    conn.execute(T.links.delete().where(removed))
    live = T.links.c.status != "removed"
    out_links = conn.execute(sa.select(T.links).where(T.links.c.source_id == merged, live)).all()
    in_links = conn.execute(sa.select(T.links).where(T.links.c.target_id == merged, live)).all()
    moved_links, disabled_links = [], []
    link_history.changing_ids(conn, [lk.id for lk in (*out_links, *in_links)])
    for lk in [*out_links, *in_links]:
        src = survivor if lk.source_id == merged else lk.source_id
        tgt = survivor if lk.target_id == merged else lk.target_id
        dup = conn.execute(sa.select(T.links.c.id).where(T.links.c.link_type_id == lk.link_type_id,
                                                         T.links.c.source_id == src, T.links.c.target_id == tgt)).scalar()
        if dup or src == tgt:
            conn.execute(T.links.update().where(T.links.c.id == lk.id).values(status="merged"))
            disabled_links.append(lk.id)
        else:
            conn.execute(T.links.update().where(T.links.c.id == lk.id).values(source_id=src, target_id=tgt))
            moved_links.append({"id": lk.id, "source": lk.source_id, "target": lk.target_id})
    conn.execute(T.assertions.update().where(T.assertions.c.object_id == merged).values(object_id=survivor))
    conn.execute(T.records.update().where(T.records.c.object_id == merged).values(object_id=survivor))
    conn.execute(T.objects.update().where(T.objects.c.id == merged).values(status="merged", merged_into=survivor,
                                                                          updated_at=T.now()))
    mid = T.new_id("mrg")
    conn.execute(T.merges.insert().values(
        id=mid, workspace_id=ws, survivor_id=survivor, merged_id=merged, actor=actor,
        undo=jsonable({"assertions": moved_assertions, "moved_links": moved_links, "disabled_links": disabled_links, **({"quiet": True} if together else {})}),
        review_task_id=review_task_id, created_at=T.now()))
    if not together:
        recompute_objects(conn, ws, {survivor}, None, f"merged {b.title} into {a.title}", recount=True)
        value_links.tie(conn, ws, touched={survivor}, goal=True)  # a value that both had names one record now
    return {"merge_id": mid, "survivor": survivor, "merged": merged, "moved_links": len(moved_links),
            "moved_assertions": len(moved_assertions)}


def undo_merge(conn: Connection, ws: str, merge_id: str, together: bool = False) -> dict:
    """``together`` is for one of many: the caller works both objects out at the end, and ``gone`` says that the survivor had left."""
    m = conn.execute(sa.select(T.merges).where(T.merges.c.workspace_id == ws, T.merges.c.id == merge_id)).first()
    if m is None:
        raise LookupError("Merge not found")
    if m.undone_at:
        raise ValueError("This merge was already undone")
    into = conn.execute(sa.select(T.objects.c.title).where(T.objects.c.id == sa.select(T.objects.c.merged_into).where(
        T.objects.c.id == m.survivor_id, T.objects.c.status == "merged").scalar_subquery())).first()
    if into:  # what it took in has moved on with it, and undoing that later would bring all of it back here
        raise ValueError(f"The record it was merged into is now part of {into.title}. Undo that merge first")
    undo = m.undo
    ids = undo.get("assertions", [])
    for i in range(0, len(ids), 500):
        conn.execute(T.assertions.update().where(T.assertions.c.id.in_(ids[i:i + 500])).values(object_id=m.merged_id))
    conn.execute(T.records.update().where(T.records.c.object_id == m.survivor_id,
                                          T.records.c.id.in_(sa.select(T.assertions.c.record_id)
                                                             .where(T.assertions.c.id.in_(ids[:5000]))))
                 .values(object_id=m.merged_id))
    link_history.changing_ids(conn, [*(lk["id"] for lk in undo.get("moved_links", [])), *undo.get("disabled_links", [])])
    for lk in undo.get("moved_links", []):
        conn.execute(T.links.update().where(T.links.c.id == lk["id"]).values(source_id=lk["source"], target_id=lk["target"]))
    for lid in undo.get("disabled_links", []):
        conn.execute(T.links.update().where(T.links.c.id == lid, T.links.c.status == "merged").values(status="active"))
    conn.execute(T.objects.update().where(T.objects.c.id == m.merged_id).values(status="active", merged_into=None,
                                                                               updated_at=T.now()))
    conn.execute(T.merges.update().where(T.merges.c.id == merge_id).values(undone_at=T.now()))
    gone = conn.execute(sa.select(T.objects.c.status).where(T.objects.c.id == m.survivor_id)).scalar() == "retired"
    # The duplicate question is open again, so it goes back to the queue (also for merges made
    # from the object page rather than from the review).
    r = T.review_tasks.c
    conn.execute(T.review_tasks.update().where(
        r.workspace_id == ws, r.kind == "duplicate", r.status != "open",
        sa.or_(r.id == m.review_task_id, r.fingerprint == mark_of(*sorted((m.survivor_id, m.merged_id))))).values(
        status="open", resolved_at=None, resolution=None))
    if together:
        return {"merge_id": merge_id, "restored": m.merged_id, "survivor": m.survivor_id, "gone": gone}
    value_links.parted(conn, ws, {m.survivor_id}, {m.merged_id})
    recompute_objects(conn, ws, {m.survivor_id, m.merged_id}, None, "merge undone", {m.merged_id} if gone else None, recount=True)
    return {"merge_id": merge_id, "restored": m.merged_id}


def export_graph(conn: Connection, ws: str, fmt: str, view: View) -> tuple[str, str]:
    types = _type_map(conn, ws)
    ltypes = _link_type_map(conn, ws)
    objs = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.status == "active")
                        .limit(100000)).all()
    links = conn.execute(sa.select(T.links).where(T.links.c.workspace_id == ws, T.links.c.status == "active")
                         .limit(200000)).all()
    if fmt == "graphml":
        g = nx.MultiDiGraph()
        for o in objs:
            g.add_node(o.id, type=types.get(o.object_type_id, {}).get("name", ""), title=o.title, key=o.key_value,
                       properties=json.dumps(o.properties, default=str))
        for lk in links:
            g.add_edge(lk.source_id, lk.target_id, key=lk.id, type=ltypes.get(lk.link_type_id, {}).get("name", ""))
        import io
        buf = io.BytesIO()
        nx.write_graphml(g, buf)
        return buf.getvalue().decode(), "application/graphml+xml"
    doc = {"format": "datagram-graph/1", "workspace_id": ws,
           "object_types": [{"id": t["id"], "name": t["name"], "key_property": t["key_property"],
                             "properties": view.sourced(t["properties"])} for t in types.values()],
           "link_types": [{"id": t["id"], "name": t["name"], "source": t["source_type_id"], "target": t["target_type_id"],
                           "via": t["via_property"]} for t in ltypes.values()],
           "objects": [{"id": o.id, "type_id": o.object_type_id, "key": o.key_value, "title": o.title,
                        "properties": o.properties} for o in objs],
           "links": [{"id": lk.id, "type_id": lk.link_type_id, "source": lk.source_id, "target": lk.target_id}
                     for lk in links]}
    return json.dumps(jsonable(doc), indent=1), "application/json"


def bfs_ids(adj: dict, start: str, limit: int) -> list[str]:
    seen, q = {start}, deque([start])
    while q and len(seen) < limit:
        for n in adj.get(q.popleft(), ()):
            if n not in seen:
                seen.add(n)
                q.append(n)
    return list(seen)


__all__ = ["graph_view", "neighbors", "shortest_path", "graph_stats", "object_detail", "lineage",
           "merge_objects", "undo_merge", "export_graph", "_h"]
