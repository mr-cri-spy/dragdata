"""What depends on this: the question to ask before deleting a file or changing the ontology.

Two answers, both exact and without a model:

* ``usage`` reads the definitions. For one object type it lists the columns that feed each property,
  and every interface, metric, rule, action and automatic request that reads or sets it.
* ``without_file`` deletes the file for real inside a transaction, measures the result and rolls it back.
  It runs the same code as the delete itself, so the preview cannot disagree with what would happen.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import db as T
from . import graphops as G
from . import interfaces as I
from . import measures as M
from .pipeline import remove_file
from .visibility import EVERYTHING

MAX_VALUES = 60_000  # values of one file that a preview will take out and put back, a few seconds
MAX_MEASURES = 25


class Busy(RuntimeError):
    """Something else is changing the same objects."""


# --------------------------------------------------------------------------- definitions
def usage(conn: Connection, ws: str, type_id: str, role: str = "viewer") -> dict | None:
    """What feeds each property of one type, and what uses it. ``property`` is null where the whole type is used.

    Automatic requests are listed for an owner only, as everywhere else."""
    types = G._type_map(conn, ws)
    t = types.get(type_id)
    if t is None:
        return None
    m, d, f = T.mappings.c, T.datasets.c, T.files.c
    fed = conn.execute(sa.select(m.kind, m.property_name.label("property"), m.source_column.label("column"), d.name.label("table"),
                                 f.id.label("file_id"), f.filename).select_from(
        T.mappings.join(T.datasets, d.id == m.dataset_id).join(T.files, f.id == d.file_id)).where(
        m.workspace_id == ws, m.object_type_id == type_id, m.kind.in_(("key", "property", "link", "linked_property")), f.deleted_at.is_(None),
        f.status != "SUPERSEDED").order_by(f.filename, d.name, m.source_column)).mappings().all()
    found = [{**u, "reads": _joined(u["reads"])} for u in _uses(conn, ws, type_id)
             if u["reads"] and (role == "owner" or u["kind"] != "automation")]
    return {"type": {"id": t["id"], "name": t["name"]}, "properties": [p["name"] for p in t["properties"]],
            "fed_by": [{k: r[k] for k in ("property", "column", "table", "file_id", "filename")} for r in fed], "used_by": found}


def _joined(reads: list[dict]) -> list[dict]:
    """One entry for each property, however many ways it is used."""
    out: dict[str | None, list[str]] = {}
    for r in reads:
        if r["how"] not in out.setdefault(r["property"], []):
            out[r["property"]].append(r["how"])
    return [{"property": p, "how": ", ".join(h)} for p, h in out.items()]


def _uses(conn: Connection, ws: str, type_id: str) -> Iterator[dict]:
    names: dict[str, dict[str, str] | None] = {type_id: None}  # what a definition may be about -> its names for our properties
    for i in I.list_interfaces(conn, ws):
        for x in i["implementations"]:
            if x["object_type_id"] == type_id:
                names[i["id"]] = x["properties"]
                yield {"kind": "interface", "name": i["name"], "title": i["name"],
                       "reads": [{"property": own, "how": f"as {shared}"} for shared, own in x["properties"].items()]}

    def reads(about: str, pairs: list[tuple[str | None, str]]) -> list[dict]:
        if about not in names:
            return []
        own = names[about]
        return [{"property": p if p is None or own is None else own.get(p), "how": how} for p, how in pairs]

    links = {k: lt for k, lt in G._link_type_map(conn, ws).items() if type_id in (lt["source_type_id"], lt["target_type_id"])}
    x = T.measures.c
    rows = conn.execute(sa.select(x.id, x.name, x.definition).where(x.workspace_id == ws).order_by(x.kind.desc(), x.title)).all()
    by_measure: dict[str, list[dict]] = {}
    titles: dict[str, str] = {}
    saved = {r.name: M.MeasureDefinition.model_validate(r.definition) for r in rows}

    def of(d: M.MeasureDefinition) -> list[dict]:
        pairs: list[tuple[str | None, str]] = []
        if d.property:
            pairs.append((d.property, {"sum": "adds it up", "avg": "averages it", "count_distinct": "counts its different values",
                                       "min": "finds the smallest", "max": "finds the largest"}[d.aggregate]))
        if d.group_by:
            pairs.append((d.group_by, "groups by it"))
        pairs += [(c.property, "a condition") for c in d.conditions if c.property]
        got = reads(d.object_type_id, pairs or [(None, "counts these objects")])
        if d.object_type_id not in names and any(c.link_type_id in links for c in d.conditions):
            got = [{"property": None, "how": "a condition on links"}]
        return got

    for r in rows:
        d = saved[r.name]
        got = of(d)
        if d.over and d.over in saved:
            got += [{"property": g["property"], "how": f"through {saved[d.over].title}"} 
                    # the split of the metric above replaces its own
                    for g in of(saved[d.over].model_copy(update={"group_by": d.group_by}))]
        by_measure[r.id], titles[r.id] = got, d.title
        yield {"kind": d.kind, "name": d.name, "title": d.title, "reads": got}

    a = T.action_types.c
    by_action: dict[str, list[dict]] = {}
    for act in conn.execute(sa.select(a.id, a.name, a.title, a.definition).where(
            a.workspace_id == ws, a.status == "active").order_by(a.title)):
        ad = act.definition
        pairs = [(e["property"], "changes it") for e in ad["edits"] if e["op"] == "set_property"]
        pairs += [(c["property"], "a check") for c in ad["checks"] if c.get("property")]
        got = reads(ad["object_type_id"], pairs or [(None, "applies to these objects")])
        if any(p.get("object_type_id") in names for p in ad["parameters"]):
            got.append({"property": None, "how": "asks for one as an input"})
        for e in ad["edits"]:
            if e["op"] == "set_linked" and e["object_type_id"] == type_id:
                got.append({"property": e["property"], "how": "changes it on linked records"})
                if e.get("only_if"):
                    got.append({"property": e["only_if"]["property"], "how": "a condition"})
            if e["op"] == "create_object" and e["object_type_id"] == type_id:
                got += [{"property": None, "how": "creates one"},
                        *({"property": v["property"], "how": "fills it in on a new one"} for v in e["values"])]
        by_action[act.id], titles[act.id] = got, act.title
        yield {"kind": "action", "name": act.name, "title": act.title, "reads": got}

    u = T.automations.c
    for auto in conn.execute(sa.select(u.id, u.measure_id, u.action_type_id).where(u.workspace_id == ws).order_by(u.id)):
        both = {g["property"]: g for g in [*by_measure.get(auto.measure_id, []), *by_action.get(auto.action_type_id, [])]}
        if both and auto.measure_id in titles and auto.action_type_id in titles:
            yield {"kind": "automation", "name": auto.id, "title": f"{titles[auto.measure_id]}, then {titles[auto.action_type_id]}",
                   "reads": [{"property": p, "how": "through its rule or action"} for p in both]}


# --------------------------------------------------------------------------- a file that is not there
def without_file(engine: Engine, ws: str, file_id: str) -> dict:
    """What deleting the file would change: objects, links, and the value of each metric and rule before and after."""
    with engine.connect() as conn, conn.begin() as tx:
        try:
            if conn.dialect.name == "postgresql":  # give up before a real load has to wait for a preview
                conn.execute(sa.text("SET LOCAL lock_timeout = '1s'"))
            return _without(conn, ws, file_id)
        except sa.exc.OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) in ("55P03", "40P01") or "locked" in str(exc.orig):
                raise Busy("DataGram is changing the same objects right now. Try again in a moment") from exc
            raise
        finally:
            tx.rollback()


def _without(conn: Connection, ws: str, file_id: str) -> dict:
    o, a, lk = T.objects.c, T.assertions.c, T.links.c
    mine = sa.select(a.object_id).where(a.workspace_id == ws, a.file_id == file_id)
    values = conn.execute(sa.select(sa.func.count()).select_from(T.assertions).where(
        a.workspace_id == ws, a.file_id == file_id)).scalar_one()
    if values > MAX_VALUES:
        return {"measured": False, "note": f"This file holds {values:,} values, too many to try out here. "
                                           "Its values go away, and so does each object that no other file mentions"}
    types = G._type_map(conn, ws)

    def objects() -> dict[str, tuple]:
        return {r.id: (r.object_type_id, r.status, r.properties) for r in conn.execute(
            sa.select(o.id, o.object_type_id, o.status, o.properties).where(o.workspace_id == ws, o.id.in_(mine)))}

    def links() -> int:
        return conn.execute(sa.select(sa.func.count()).select_from(T.links).where(
            lk.workspace_id == ws, lk.status == "active")).scalar_one()

    before, had = objects(), links()
    touched_types = {tid for tid, *_ in before.values()}
    names = _touched_measures(conn, ws, touched_types)
    old = {n: _value(conn, ws, n) for n in names[:MAX_MEASURES]}
    remove_file(conn, ws, file_id, "preview")
    after = {}
    ids = sorted(before)
    for i in range(0, len(ids), 500):
        after.update({r.id: (r.status, r.properties) for r in conn.execute(
            sa.select(o.id, o.status, o.properties).where(o.id.in_(ids[i:i + 500])))})
    counts: dict[str, Counter] = defaultdict(Counter)
    for oid, (tid, status, props) in before.items():
        if status != "active":
            continue
        now, left = after[oid]
        what = "removed" if now != "active" else "changed" if left != props else "unchanged"
        counts[tid][what] += 1
    new = {n: _value(conn, ws, n) for n in old}

    def shown(n: str) -> dict:
        a, b = {**old[n]}, new[n]
        was, now = a.pop("groups"), b["groups"]
        changed = sum(was.get(g) != now.get(g) for g in was.keys() | now.keys())
        return {**a, "after": b["before"], "problem": b["problem"], "groups_changed": changed,
                "moved": a["before"] != b["before"] or changed > 0}
    return {"measured": True, "note": None, "links_removed": max(0, had - links()),
            "objects": [{"type": types[tid]["name"] if tid in types else "Unknown", "removed": c["removed"], "changed": c["changed"],
                         "unchanged": c["unchanged"]} for tid, c in sorted(counts.items(), key=lambda x: -x[1]["removed"])],
            "measures": [shown(n) for n in old],
            "measures_not_checked": max(0, len(names) - MAX_MEASURES)}


def _touched_measures(conn: Connection, ws: str, type_ids: set[str]) -> list[str]:
    """Metrics and rules that read one of these types, directly, through an interface, a link or another metric."""
    shapes = {i["id"]: {x["object_type_id"] for x in i["implementations"]} for i in I.list_interfaces(conn, ws)}
    links = {k for k, lt in G._link_type_map(conn, ws).items() if type_ids & {lt["source_type_id"], lt["target_type_id"]}}
    m = T.measures.c
    rows = [M.MeasureDefinition.model_validate(d) for d in conn.execute(sa.select(m.definition).where(
        m.workspace_id == ws).order_by(m.kind, m.title)).scalars()]
    direct = {d.name for d in rows if shapes.get(d.object_type_id, {d.object_type_id}) & type_ids
              or any(c.link_type_id in links for c in d.conditions)}
    return [d.name for d in rows if d.name in direct or d.over in direct]


def _value(conn: Connection, ws: str, name: str) -> dict:
    m = M.list_measures(conn, ws, EVERYTHING, name, every_group=True)[0]
    return {"name": name, "title": m["title"], "kind": m["kind"], "percent": m["percent"],
            "before": m["result"]["value"] if m["result"] else None, "problem": m["problem"],
            "groups": {g["group"]: g["value"] for g in (m["result"] or {}).get("groups", [])}}
