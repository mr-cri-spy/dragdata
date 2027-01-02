"""Give a property a better name without breaking anything that uses it.

A rename changes the label and nothing else. In one transaction it renames the property on the type, on every
object with its evidence, and in each interface, metric, rule, action and open request that names it. The type
remembers the former name, so that a file loaded later under the old column still feeds the same property, and
past values are still found.

Stored versions of an object are history and are not rewritten. ``past`` reads them through ``as_named``.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import attached, conditions, row_limits
from . import db as T
from .visibility import current_names
from .visibility import renamed as rename_limit

__all__ = ["RenameError", "as_named", "current_names", "only_feeder", "rename_property"]
NEW_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")
# DataGram writes these types itself, under names that its own code reads.
FIXED = {"cashflow_domain_pack", "domain_pack", "system"}


class RenameError(ValueError):
    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


# --------------------------------------------------------------------------- former names
def as_named(properties: Iterable[dict], at: datetime) -> dict[str, str]:
    """Name in use at ``at`` -> the name now, for properties renamed since then."""
    out: dict[str, str] = {}
    for p in properties:
        for w in sorted(p.get("was", ()), key=lambda w: w["until"], reverse=True):  # the oldest that applies wins
            if at < T.aware(datetime.fromisoformat(w["until"])):
                out = {k: v for k, v in out.items() if v != p["name"]} | {w["name"]: p["name"]}
    return out


# --------------------------------------------------------------------------- the rename
def only_feeder(conn: Connection, mapping: Any) -> bool:
    """True when no other column of a live file feeds the property that ``mapping`` feeds."""
    m, d, f = T.mappings.c, T.datasets.c, T.files.c
    return conn.execute(sa.select(m.id).select_from(
        T.mappings.join(T.datasets, d.id == m.dataset_id).join(T.files, f.id == d.file_id)).where(
        m.object_type_id == mapping["object_type_id"], m.property_name == mapping["property_name"], m.id != mapping["id"],
        m.kind.in_(("key", "property", "link", "linked_property")), f.deleted_at.is_(None),
        f.status != "SUPERSEDED").limit(1)).first() is None


def why_not(conn: Connection, t: Any, old: str, new: str) -> tuple[str, int] | None:
    """Why the property cannot get this name, or None."""
    names = {p["name"] for p in t["properties"]}
    if old not in names:
        return f"{t['name']} has no property {old!r}", 404
    if not NEW_NAME.fullmatch(new):
        return "Use letters, digits and underscores, and start with a letter", 422
    if new == old:
        return "That is its name already", 422
    if any(n.casefold() == new.casefold() for n in names - {old}):
        return f"{t['name']} already has a property {new}", 409
    f = T.calculated_properties.c
    if any(n.casefold() == new.casefold() for n in conn.execute(sa.select(f.name).where(f.object_type_id == t["id"])).scalars()):
        return f"A formula of {t['name']} is already called {new}", 409
    if new == "name" and t["title_property"] != old:
        return "“name” is what an object is called, so only the title property can have that name", 422
    a, o = T.assertions.c, T.objects.c
    if t["origin"] in FIXED or conn.execute(sa.select(a.id).join(T.objects, o.id == a.object_id).where(
            o.object_type_id == t["id"], a.property == old, a.file_id.is_(None), a.transform.notin_(("manual_edit", "review_decision"))).limit(1)).first():
        return f"DataGram fills in {old} itself and needs it under this name", 409
    return None


def rename_property(conn: Connection, ws: str, type_id: str, old: str, new: str, actor: str) -> dict:
    """Rename a property everywhere. Returns how many objects have it and the titles of the definitions updated."""
    from .dashboards import renamed as in_dashboards  # these read former names from here
    from .explorations import renamed as in_explorations
    from .formulas import renamed as in_formulas
    from .matching import renamed as in_matching
    from .pipeline import _record_ontology_change
    from .saved_sql import renamed as in_queries
    t = conn.execute(sa.select(T.object_types).where(
        T.object_types.c.workspace_id == ws, T.object_types.c.id == type_id).with_for_update(key_share=True)).mappings().first()
    if t is None:
        raise RenameError("Object type not found", 404)
    if problem := why_not(conn, t, old, new):
        raise RenameError(*problem)
    now = T.now()
    props = []
    for p in t["properties"]:
        if p["name"] == old:
            p = {**p, "name": new, "was": [*p.get("was", ()), {"name": old, "until": now.isoformat()}]}
        props.append(p)
    values = {"properties": props, "version": t["version"] + 1, "updated_at": now}
    for k in ("key_property", "title_property"):
        if t[k] == old:
            values[k] = new
    if old == "name" and not t["title_property"]:
        values["title_property"] = new  # "name" is the title of an object whose type names none
    conn.execute(T.object_types.update().where(T.object_types.c.id == type_id).values(**values))
    m = T.mappings
    conn.execute(m.update().where(m.c.workspace_id == ws, m.c.object_type_id == type_id, m.c.property_name == old)
                 .values(property_name=new))
    lt = T.link_types
    conn.execute(lt.update().where(lt.c.workspace_id == ws, lt.c.source_type_id == type_id, lt.c.via_property == f"values:{old}")
                 .values(via_property=f"values:{new}"))
    conn.execute(T.link_goals.update().where(T.link_goals.c.property == old, T.link_goals.c.link_type_id.in_(
        sa.select(lt.c.id).where(lt.c.workspace_id == ws, lt.c.target_type_id == type_id))).values(property=new))
    rename_limit(conn, type_id, old, new)
    row_limits.renamed(conn, ws, type_id, old, new)
    in_matching(conn, type_id, old, new)
    changed = _objects(conn, ws, type_id, old, new, now)
    _requests(conn, ws, type_id, old, new)
    f = T.calculated_properties.c  # where a formula has the old name too, everything else means that formula
    shared = conn.execute(sa.select(f.id).where(f.object_type_id == type_id, f.name == old)).first() is not None
    updated = [*([] if shared else in_formulas(conn, ws, type_id, old, new)), *_definitions(conn, ws, type_id, old, new, not shared),
               *([] if shared else in_dashboards(conn, ws, type_id, old, new)),
               *([] if shared else in_explorations(conn, ws, type_id, old, new)),
               *([] if shared else in_queries(conn, ws, type_id, old, new))]
    _record_ontology_change(conn, ws, {"op": "rename_property", "type": t["name"], "property": old, "to": new,
                                       "updated": updated}, actor=actor)
    return {"objects": changed, "updated": updated}


def _objects(conn: Connection, ws: str, type_id: str, old: str, new: str, now: datetime) -> int:
    o, a = T.objects, T.assertions
    ids = list(conn.execute(sa.select(o.c.id).where(o.c.object_type_id == type_id).order_by(o.c.id)).scalars())
    n = 0
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        # Locked first: an edit under way finishes, and its evidence is then renamed too.
        rows = conn.execute(sa.select(o).where(o.c.id.in_(part)).order_by(o.c.id).with_for_update()).all()
        conn.execute(a.update().where(a.c.object_id.in_(part), a.c.property == old).values(property=new))
        attached.renamed(conn, part, old, new)
        updates, versions = [], []
        for r in rows:
            if old not in (r.properties or {}):
                continue
            value, version = r.properties[old], r.version + 1
            after = {new if k == old else k: v for k, v in r.properties.items()}
            updates.append({"oid": r.id, "properties": after, "version": version, "updated_at": now, "conflicts": [
                {**c, "property": new} if c["property"] == old else c for c in r.conflicts or []]})
            versions.append({"id": T.new_id("ver"), "workspace_id": ws, "object_id": r.id, "version": version,
                             "properties": after, "changed": {old: {"from": value, "to": None}, new: {"from": None, "to": value}},
                             "job_id": None, "reason": f"property renamed: {old} -> {new}"[:200], "created_at": now})
        if updates:
            conn.execute(o.update().where(o.c.id == sa.bindparam("oid")), updates)
            conn.execute(T.object_versions.insert(), versions)
            n += len(updates)
    return n


def _requests(conn: Connection, ws: str, type_id: str, old: str, new: str) -> None:
    """Questions that name the property stay open, and one that was answered is not asked again."""
    r = T.review_tasks
    named = conn.execute(sa.select(r).where(r.c.workspace_id == ws, r.c.kind != "duplicate", sa.or_(
        r.c.status == "open", r.c.kind == "conflict"))).all()
    mine: set[str] = set()
    ids = sorted({str(x.payload["object_id"]) for x in named if (x.payload or {}).get("object_id")})
    for i in range(0, len(ids), 500):
        mine |= set(conn.execute(sa.select(T.objects.c.id).where(
            T.objects.c.id.in_(ids[i:i + 500]), T.objects.c.object_type_id == type_id)).scalars())

    def in_each(e: dict, *keys: str) -> dict:
        return _in_each(e, old, new, *keys)

    def renamed(v: dict) -> dict:
        return {**v, "property": new} if v["property"] == old else v

    def edit(e: dict, own: bool) -> dict:
        e = in_each(e, "property") if own else e
        if e.get("object_type_id", type_id if own else None) != type_id:
            return e
        e = {**e, "property": new} if e.get("property") == old else e
        if e.get("values"):  # of a record it creates
            e = {**e, "values": [renamed(v) for v in e["values"]]}
        e = in_each(e, "linked")
        only = e.get("only_if")
        return {**e, "only_if": {**only, "property": new}} if only and only["property"] == old else e

    for x in named:
        p, own = dict(x.payload or {}), (x.payload or {}).get("object_id") in mine
        if own and p.get("property") == old:
            p["property"] = new
        if p.get("edits"):
            p["edits"] = [edit(e, own) for e in p["edits"]]
        if p.get("changes"):  # what a function decided, and what the approval compares it with
            from . import by_function as BF  # it builds on this module
            same = (p.get("worked_out") or {}).get(BF.CODE) == BF.digest(p["changes"])
            p["changes"] = [{**c, "values": [renamed(v) for v in c["values"]]} if c.get("values") and c.get("object_type_id") == type_id else c for c in p["changes"]]
            if same:
                p["worked_out"] = {**p["worked_out"], BF.CODE: BF.digest(p["changes"])}
        if p.get("reads"):  # both names, as a limit on either one must keep the request hidden
            p["reads"] = p["reads"] + [[type_id, new] for tid, name in p["reads"] if (tid, name) == (type_id, old)]
        if p == x.payload:
            continue
        values: dict[str, Any] = {"payload": p}
        if x.kind == "conflict":
            values["fingerprint"] = x.fingerprint.replace(f":{old}:", f":{new}:", 1)
            values["title"] = x.title.replace(f"Conflicting {old} for", f"Conflicting {new} for", 1)[:400]
        conn.execute(r.update().where(r.c.id == x.id).values(**values))


def _in_each(e: dict, old: str, new: str, *keys: str) -> dict:
    """The function of a linked edit reads properties of the object (``property``) and of the records (``linked``)."""
    each = e.get("each")
    if not each:
        return e
    each = {**each, "inputs": [{k: new if k in keys and v == old else v for k, v in i.items()} for i in each["inputs"]]}
    if "linked" in keys and each.get("sort_by") == old:
        each["sort_by"] = new
    return {**e, "each": each}


def _definitions(conn: Connection, ws: str, type_id: str, old: str, new: str, measures: bool = True) -> list[str]:
    """Rename it in what people defined. Versions stay as they are, as each definition still does the same."""
    def fix(part: dict | None, *keys: str) -> dict | None:
        return part and {k: new if k in keys and v == old else v for k, v in part.items()}

    updated: list[str] = []
    now = T.now()

    def store(table: sa.Table, row: Any, title: str, after: dict) -> None:
        if after != row.definition:
            conn.execute(table.update().where(table.c.id == row.id).values(definition=after, updated_at=now))
            updated.append(title)

    for r in conn.execute(sa.select(T.interfaces).where(T.interfaces.c.workspace_id == ws).order_by(T.interfaces.c.name)).all():
        store(T.interfaces, r, r.name, {**r.definition, "implementations": [
            {**i, "properties": {k: new if v == old else v for k, v in i["properties"].items()}}
            if i["object_type_id"] == type_id else i for i in r.definition["implementations"]]})
    x = T.measures
    for r in conn.execute(sa.select(x).where(x.c.workspace_id == ws, x.c.object_type_id == type_id, sa.true() if measures else sa.false()).order_by(x.c.title)).all():
        d = fix(r.definition, "property", "times", "group_by", "then_by") or {}
        store(x, r, r.title, {**d, "conditions": [fix(c, "property") for c in d.get("conditions", [])]})
    x = T.action_types  # a retired one too: it can be brought back
    for r in conn.execute(sa.select(x).where(x.c.workspace_id == ws).order_by(x.c.title)).all():
        d = dict(r.definition)
        own = d["object_type_id"] == type_id
        if own:
            d["checks"] = [conditions.renamed(c, {old: new}) for c in d["checks"]]
            if "notify" in d:
                d["notify"] = [fix(n, "property") for n in d["notify"]]
            if "lookups" in d:
                d["lookups"] = [{**k, "inputs": [fix(i, "property") for i in k["inputs"]]} for k in d["lookups"]]
        d["parameters"] = [conditions.renamed_input(p, {old: new} if own else {}, {old: new} if p.get("object_type_id") == type_id else {})
                           for p in d["parameters"]]
        asks = {p["name"] for p in d["parameters"] if p.get("object_type_id") == type_id}
        if "lookups" in d:
            d["lookups"] = [fix(k, "property") if k.get("chosen") in asks else k for k in d["lookups"]]
        d["edits"] = [_in_each(e, old, new, "property") if own else e for e in d["edits"]]
        d["edits"] = [{**e, "inputs": [fix(i, "property") for i in e["inputs"]]} if own and e["op"] == "by_function" else e for e in d["edits"]]
        d["edits"] = [
            _in_each({**(fix(e, "property") or {}), "only_if": fix(e.get("only_if"), "property")}, old, new, "linked")
            if e["op"] == "set_linked" and e["object_type_id"] == type_id else
            {**e, "values": [fix(v, "property") for v in e["values"]]}
            if e["op"] == "create_object" and e["object_type_id"] == type_id else
            fix(e, "property") if e["op"] == "set_property" and own else e for e in d["edits"]]
        store(x, r, r.title, d)
    return updated
