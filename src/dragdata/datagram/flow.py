"""How data flows through a workspace: sources and files, the tables made from them, the types they fill, and the metrics,
rules, dashboards and actions that use those. One graph of definitions, not of records, so it stays small.

Which file feeds which type comes from the mappings, and what uses a type comes from ``impact``, so that this page and the
warnings before a change can never disagree."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import cashflow_feed as CF
from . import dashboards as DB
from . import db as T
from . import graphops as G
from . import impact
from . import measures as M
from .combine import _refs
from .visibility import EVERYTHING, View

MANY = 40  # files above this are shown together when they fill the same types
_FILLS = ("key", "property", "link", "linked_property")  # a column that links to a record also makes that record


class _Graph:
    def __init__(self) -> None:
        self.nodes: dict[str, dict] = {}
        self.edges: dict[tuple[str, str], str] = {}

    def node(self, id: str, kind: str, title: str, **more: Any) -> str:
        self.nodes[id] = {"id": id, "kind": kind, "title": title, **more}
        return id

    def edge(self, a: str, b: str, how: str) -> None:
        if a != b:
            self.edges.setdefault((a, b), how)


def flow(conn: Connection, ws: str, role: str, view: View = EVERYTHING) -> dict:
    g, owner = _Graph(), role == "owner"
    types = G._type_map(conn, ws)
    f, d, m = T.files.c, T.datasets.c, T.mappings.c
    files = {r.id: r for r in conn.execute(sa.select(f.id, f.filename, f.created_at, f.status).where(
        f.workspace_id == ws, f.deleted_at.is_(None), f.duplicate_of.is_(None),
        f.id.in_(sa.select(d.file_id).where(d.workspace_id == ws)), f.status != "SUPERSEDED").order_by(f.created_at))}
    rows = dict(conn.execute(sa.select(d.file_id, sa.func.sum(d.row_count)).where(d.workspace_id == ws).group_by(d.file_id)).all())
    fills: dict[str, set[str]] = defaultdict(set)
    for fid, tid in conn.execute(sa.select(d.file_id, m.object_type_id).join(T.mappings, m.dataset_id == d.id).where(
            d.workspace_id == ws, m.kind.in_(_FILLS), m.object_type_id.is_not(None)).distinct()):
        fills[fid].add(tid)
    for fid, tid in conn.execute(sa.select(d.file_id, d.object_type_id).where(d.workspace_id == ws, d.object_type_id.is_not(None))):
        fills[fid].add(tid)

    for t in types.values():
        g.node(t["id"], "type", t["name"], link=f"objects:{t['id']}")
    # ---- where data comes in
    s, r = T.data_sources.c, T.source_runs.c
    pulled = {x.file_id: x.source_id for x in conn.execute(sa.select(r.file_id, r.source_id).where(r.workspace_id == ws, r.file_id.is_not(None)))}
    sources = {x.id: x for x in conn.execute(sa.select(s.id, s.name, s.config, s.every).where(s.workspace_id == ws))}
    made = {x.id for x in sources.values() if x.config["kind"] == "tables"}
    at: dict[str, list[str]] = defaultdict(list)  # file name -> the nodes that hold it
    alone, held = [], {}
    for x in files.values():
        sid = pulled.get(x.id)
        if sid in made:
            held[sid] = rows.get(x.id)
            at[x.filename].append(sid)
            for tid in fills[x.id]:
                g.edge(sid, tid, "fills it")
        else:
            alone.append(x)
    groups: dict[Any, list] = defaultdict(list)
    named = {n["file"] for sid in made for n in _refs(sources[sid].config)}
    for x in alone:
        own = len(alone) <= MANY or x.filename in named or x.id in pulled
        groups[x.id if own else frozenset(fills[x.id])].append(x)
    for members in groups.values():
        x = members[-1]
        title = x.filename if len(members) == 1 else f"{len(members)} files such as {x.filename}"
        g.node(x.id, "file", title, at=x.created_at, rows=sum(rows.get(y.id) or 0 for y in members),
               problem="Needs a look" if any(y.status in ("NEEDS_REVIEW", "FAILED", "HELD") for y in members) else None, link=f"file:{x.id}")
        for y in members:
            at[y.filename].append(x.id)
        for tid in {t for y in members for t in fills[y.id]}:
            g.edge(x.id, tid, "fills it")
        if owner and pulled.get(x.id) in sources:
            g.edge(pulled[x.id], x.id, "pulled from it")
    last = {}
    for ran in conn.execute(sa.select(r.source_id, r.status, r.message, r.started_at, r.rows).where(r.workspace_id == ws).order_by(r.started_at)):
        last[ran.source_id] = ran
    for x in sources.values():
        if x.id not in made and not owner:
            continue
        run = last.get(x.id)
        bad = run.status if run and run.status in ("held", "failed") else None
        problem = (f"{bad.capitalize()}: {run.message}" if owner else "The last run did not go through") if bad else None
        if x.id in made and run is None:
            problem = "Not worked out yet"
        elif x.id in made and run and not problem and any(
                y.created_at > run.started_at for y in files.values() if y.filename in {n["file"] for n in _refs(x.config)}):
            problem = "Out of date: a table it is made from is newer than its last run"
        g.node(x.id, "combined" if x.id in made else "source", x.name, at=run.started_at if run else None, rows=held.get(x.id) if x.id in made else run.rows if run else None,
               problem=problem,
               link="datasets" if x.id in made else "integrations")
        if x.id in made:
            for ref in _refs(x.config):
                for nid in at.get(ref["file"], ()):
                    g.edge(nid, x.id, "is combined into it")
        if CF.of(conn, x.id):
            g.node("cashflow", "cashflow", "CashFlow", link="cashflow")
            g.edge(x.id, "cashflow", "feeds it")

    # ---- what uses the types
    k = T.measures.c
    saved = {x.name: (x.id, M.MeasureDefinition.model_validate(x.definition)) for x in conn.execute(
        sa.select(k.id, k.name, k.definition).where(k.workspace_id == ws).order_by(k.title))}
    for mid, md in saved.values():
        if md.name in view.measures:
            continue
        g.node(mid, md.kind, md.title, link=f"measure:{md.name}")
    a = T.action_types.c
    actions = {x.name: x.id for x in conn.execute(sa.select(a.id, a.name, a.title).where(a.workspace_id == ws, a.status == "active"))
               if x.name not in view.actions and g.node(x.id, "action", x.title, link="actions")}
    for mid, md in saved.values():
        for _, part in md.uses():
            if part in saved:
                g.edge(saved[part][0], mid, "is part of it")
    boards = [b for b in conn.execute(sa.select(T.dashboards).where(T.dashboards.c.workspace_id == ws)) if b.id not in view.boards]
    link_types = G._link_type_map(conn, ws)
    direct: dict[str, set[str]] = {}  # dashboard -> the types it lists itself, not through a metric
    for b in boards:
        g.node(b.id, "dashboard", b.name, link=f"dashboard:{b.id}")
        body = DB.DashboardBody(name=b.name, **b.definition)
        direct[b.id] = {x for tile in body.tiles for x in (tile.object_type_id, *DB.followed(tile, link_types)) if x}
        for tile in body.tiles:
            if tile.measure in saved:
                g.edge(saved[tile.measure][0], b.id, "is shown on it")
    shapes = {i["id"]: {x["object_type_id"] for x in i["implementations"]} for i in impact.I.list_interfaces(conn, ws)}
    formulas, queries = impact.F.listed(conn, ws), impact.SQ.uses(conn, ws)
    for tid in types:
        for u in impact._uses(conn, ws, tid, formulas, queries):
            if not u["reads"]:
                continue
            how = ", ".join(dict.fromkeys(x["how"] for x in u["reads"]))[:200]
            if u["kind"] in ("metric", "rule") and u["name"] in saved:
                if any(not x["how"].startswith("through ") for x in u["reads"]):
                    g.edge(tid, saved[u["name"]][0], how)
            elif u["kind"] == "action" and u["name"] in actions:
                g.edge(tid, actions[u["name"]], how)
            elif u["kind"] == "dashboard" and (any(x["how"].startswith("over a link") for x in u["reads"]) or any(
                    tid == x or tid in shapes.get(x, ()) for x in direct.get(u["name"], ()))):
                g.edge(tid, u["name"], "is listed on it")
    if owner:
        z = T.automations.c
        for mid, aid in conn.execute(sa.select(z.measure_id, z.action_type_id).where(z.workspace_id == ws, z.active)):
            g.edge(mid, aid, "asks for it by itself")
    edges = [{"from": x, "to": y, "how": h} for (x, y), h in g.edges.items() if x in g.nodes and y in g.nodes]
    used = {x for e in edges for x in (e["from"], e["to"])}
    return {"nodes": [n for n in g.nodes.values() if n["id"] in used or n["kind"] != "type"], "edges": edges}
