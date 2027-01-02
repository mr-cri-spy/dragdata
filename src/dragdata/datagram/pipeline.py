"""The ingestion pipeline: extraction -> profiling -> schema discovery -> mapping ->
entity resolution -> graph update -> validation.

Every state change is written to ``ingestion_jobs`` and ``job_events`` in its own short
transaction so the UI sees real progress. The graph update itself runs in one transaction:
if the process dies part-way, nothing half-written remains and the job is retried after its
lease expires. Identities are deterministic, so a retry or a reprocess produces the same
objects instead of duplicates.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.engine import Connection, Engine

from . import EXTRACTION_VERSION
from . import bulk, carry, content, day_sheets
from . import db as T
from . import knowledge, labels, link_history, lists, month_sheets, value_links
from . import valid_time as V
from .discovery import TablePlan, is_own_key, may_count, plan_table, property_name
from .renames import current_names
from .duplicates import Match, Matcher, Tuning, latin
from .extract import Extraction, ExtractionError, Table, detect_format, extract
from .profiling import CODE, is_code, normalize_key, normalize_value, pascal, profile_column, quality_findings, table_concept
from .storage import ObjectStore
from .visibility import View

LOADED = ("COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_REVIEW")
TERMINAL = {*LOADED, "FAILED", "CANCELLED", "HELD"}  # held: a check stopped it (file_checks.py)
ACTIVE_STATES = ("QUEUED", "EXTRACTING", "PROFILING", "SCHEMA_DISCOVERY", "MAPPING",
                 "ENTITY_RESOLUTION", "GRAPH_UPDATING", "VALIDATING")
STAGES = ["CREATED", "UPLOADED", "STORED", "QUEUED", *ACTIVE_STATES[1:], "COMPLETED"]
DOCUMENT_CONCEPT = "document"


class Cancelled(Exception):
    pass


def _h(*parts: str, n: int = 20) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:n]


def type_id_for(ws: str, concept: str) -> str:
    return f"ot_{_h(ws, concept)}"


def object_id_for(ws: str, type_id: str, key: str) -> str:
    return f"obj_{_h(ws, type_id, key)}"


def link_type_id_for(ws: str, src: str, tgt: str, via: str) -> str:
    return f"lt_{_h(ws, src, tgt, via)}"


def jsonable(value):
    if value is None or type(value) in (str, int, bool):  # most cells
        return value
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    if isinstance(value, (dt.date, dt.datetime, dt.time)):
        return value.isoformat()
    if isinstance(value, float) and value != value:
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


# ---------------------------------------------------------------------------
# Events and state
# ---------------------------------------------------------------------------

def emit(engine: Engine, ws: str, job_id: str | None, file_id: str | None, state: str, message: str,
         detail: dict | None = None, job_state: bool = True) -> None:
    with engine.begin() as conn:
        conn.execute(T.job_events.insert().values(
            workspace_id=ws, job_id=job_id, file_id=file_id, state=state, message=message[:500],
            detail=jsonable(detail or {}), created_at=T.now()))
        if job_id and job_state:
            conn.execute(T.jobs.update().where(T.jobs.c.id == job_id).values(state=state, heartbeat_at=T.now()))
        if file_id:
            conn.execute(T.files.update().where(T.files.c.id == file_id).values(status=state, updated_at=T.now()))


def _check_cancel(engine: Engine, job_id: str) -> None:
    with engine.connect() as conn:
        flag = conn.execute(sa.select(T.jobs.c.cancel_requested).where(T.jobs.c.id == job_id)).scalar()
    if flag:
        raise Cancelled()


# ---------------------------------------------------------------------------
# Ontology helpers
# ---------------------------------------------------------------------------

def _record_ontology_change(conn: Connection, ws: str, change: dict, actor: str = "system") -> None:
    current = conn.execute(sa.select(sa.func.max(T.ontology_changes.c.version))
                           .where(T.ontology_changes.c.workspace_id == ws)).scalar() or 0
    conn.execute(T.ontology_changes.insert().values(
        id=T.new_id("ov"), workspace_id=ws, version=current + 1, change=jsonable(change), actor=actor,
        created_at=T.now()))


def ensure_object_type(conn: Connection, ws: str, concept: str, *, key_property: str | None,
                       title_property: str | None, properties: list[dict], origin: str,
                       status: str = "auto_approved", description: str = "", name: str | None = None) -> str:
    """Create or extend an object type. ``name`` overrides the display name derived from ``concept``."""
    tid = type_id_for(ws, concept)
    type_name = name or pascal(concept)
    # Locked (on PostgreSQL), so a property cannot be renamed while a file that has it is being loaded.
    row = conn.execute(sa.select(T.object_types).where(T.object_types.c.id == tid).with_for_update(key_share=True)).mappings().first()
    if row is None:
        conn.execute(T.object_types.insert().values(
            id=tid, workspace_id=ws, name=type_name, concept=concept, key_property=key_property,
            title_property=title_property, description=description, status=status, origin=origin,
            properties=jsonable(properties), version=1, created_at=T.now(), updated_at=T.now()))
        _record_ontology_change(conn, ws, {"op": "create_object_type", "type": type_name,
                                           "origin": origin, "status": status,
                                           "properties": [p["name"] for p in properties]})
        return tid
    existing = {p["name"]: p for p in row["properties"]}
    names = current_names(row["properties"])
    key_property, title_property = names.get(key_property or "", key_property), names.get(title_property or "", title_property)
    added = []
    for p in properties:
        p = {**p, "name": names.get(p["name"], p["name"])}
        if p["name"] not in existing:
            existing[p["name"]] = p
            added.append(p["name"])
        else:
            sources = set(existing[p["name"]].get("sources", [])) | set(p.get("sources", []))
            existing[p["name"]] = {**existing[p["name"]], "sources": sorted(sources)}
    values: dict = {"properties": jsonable(list(existing.values())), "updated_at": T.now()}
    if row["name"] != type_name and row["name"] == pascal(concept):
        # The type still carries the derived name; a name chosen by an editor is never overwritten.
        values["name"] = type_name
        _record_ontology_change(conn, ws, {"op": "rename_type", "type": row["name"], "to": type_name})
    if key_property and not row["key_property"]:
        values["key_property"] = key_property
    if title_property and not row["title_property"] and not View.load(conn, ws).hides(tid, title_property) and not any(
            p["name"] == title_property and p.get("type") in ("file", "list of file", "area") for p in row["properties"]):
        values["title_property"] = title_property
    if added:
        values["version"] = row["version"] + 1
        _record_ontology_change(conn, ws, {"op": "add_properties", "type": row["name"], "properties": added})
    conn.execute(T.object_types.update().where(T.object_types.c.id == tid).values(**values))
    return tid


def ensure_link_type(conn: Connection, ws: str, src: str, tgt: str, via: str, name: str, rationale: str,
                     status: str = "auto_approved") -> str:
    """The link type for this column, created if new.

    The id comes from the column, but ``Customer_ID`` in one file and ``customer_id`` or
    ``Customer No`` in the next name the same relationship, so a type that already has this name
    between these two object types is reused.
    """
    lid = link_type_id_for(ws, src, tgt, via)
    lt = T.link_types.c
    known = conn.execute(sa.select(lt.id).where(lt.workspace_id == ws, sa.or_(lt.id == lid, sa.and_(
        lt.name == name, lt.source_type_id == src, lt.target_type_id == tgt)))).scalars().all()
    if known:
        return lid if lid in known else known[0]
    conn.execute(T.link_types.insert().values(
        id=lid, workspace_id=ws, name=name, source_type_id=src, target_type_id=tgt, via_property=via,
        status=status, rationale=rationale, created_at=T.now()))
    _record_ontology_change(conn, ws, {"op": "create_link_type", "name": name, "via": via})
    return lid


ROWS_AT_ONCE = 1_000   # written together
KNOWN_AT_ONCE = 5_000  # compared with what is stored


@dataclass
class Rules:
    """How the records of a workspace are worked out from what is said about them."""
    type_props: dict[str, tuple[str | None, str | None]]  # by type: its key and its title
    groups: dict[str, list[list[str]]]
    view: View  # everyone sees a title, so nothing hidden becomes one

    @classmethod
    def load(cls, conn: Connection, ws: str) -> Rules:
        from . import together  # it builds on this module
        type_props, groups = {}, {}
        for t, key, title, defined in conn.execute(sa.select(
                T.object_types.c.id, T.object_types.c.key_property, T.object_types.c.title_property, T.object_types.c.properties)
                .where(T.object_types.c.workspace_id == ws)):
            type_props[t], groups[t] = (key, title), [*together.of(defined).values()]
        return cls(type_props, groups, View.load(conn, ws))

    def of(self, type_id: str) -> tuple:
        return self.type_props.get(type_id), self.groups.get(type_id)

    def title(self, type_id: str, now: str, is_stub: bool, props: dict) -> str:
        tp = self.type_props.get(type_id, (None, None))[1]
        if tp and props.get(tp) not in (None, "") and not self.view.hides(type_id, tp):
            return str(lists.text(props[tp]))
        if not is_stub and props.get("name") and not self.view.hides(type_id, "name"):
            return str(props["name"])
        return now


# ---------------------------------------------------------------------------
# Graph write context: batches inserts for one job inside one transaction
# ---------------------------------------------------------------------------

@dataclass
class GraphWriter:
    conn: Connection
    ws: str
    job_id: str | None  # none when a person asked for it
    file_id: str
    filename: str
    stats: dict = field(default_factory=lambda: defaultdict(int))
    known: dict[str, dict] = field(default_factory=dict)  # object id -> {"is_stub": bool}
    absent: set[str] = field(default_factory=set)         # looked up, and not in the database
    object_rows: dict[str, dict] = field(default_factory=dict)  # new objects, not yet written
    enriched: list[str] = field(default_factory=list)     # stored stubs that now have a row of their own
    touched: set[str] = field(default_factory=set)
    created: set[str] = field(default_factory=set)
    link_rows: dict[tuple, dict] = field(default_factory=dict)
    record_rows: list[dict] = field(default_factory=list)
    assertion_rows: list[dict] = field(default_factory=list)
    period_rows: list[dict] = field(default_factory=list)
    stayed: bool = False  # the rows that did not change are as they were, so little was written
    quick: bool = False    # nothing has dates of its own, so what counts does not depend on the day
    settles: bool = False  # all of the file is one table, so nothing later in it says more about a record
    rules: Rules | None = None  # how records are worked out; without it that is only done at the end
    alone: set[str] = field(default_factory=set)      # one row says all about each of these
    settled: set[str] = field(default_factory=set)    # new, and written as they will be
    said: dict[str, dict[str, set[str]]] = field(default_factory=dict)  # known objects: what this file says, not compared yet
    same: set[str] = field(default_factory=set)       # all that was said about them is what they show
    differs: set[str] = field(default_factory=set)
    linked: set[str] = field(default_factory=set)     # their links were written before

    def preload(self, type_id: str, keys: set[str]) -> None:
        missing = [object_id_for(self.ws, type_id, k) for k in keys]
        missing = [m for m in missing if m not in self.known]
        for i in range(0, len(missing), 500):
            chunk = missing[i:i + 500]
            for oid, stub, merged in self.conn.execute(
                    sa.select(T.objects.c.id, T.objects.c.is_stub, T.objects.c.merged_into)
                    .where(T.objects.c.id.in_(chunk))).all():
                info = {"is_stub": stub, "exists": True}
                if merged:
                    info["redirect"] = _resolve_owner_object(self.conn, self.ws, oid)
                self.known[oid] = info
        self.absent.update(m for m in missing if m not in self.known)

    def object(self, type_id: str, key: str, title: str, stub: bool) -> str:
        oid = object_id_for(self.ws, type_id, key)
        info = self.known.get(oid)
        if info is None and oid not in self.absent:
            row = self.conn.execute(sa.select(T.objects.c.is_stub, T.objects.c.merged_into)
                                    .where(T.objects.c.id == oid)).first()
            if row is not None:
                info = {"is_stub": row.is_stub, "exists": True}
                if row.merged_into:
                    info["redirect"] = _resolve_owner_object(self.conn, self.ws, oid)
                self.known[oid] = info
        if info is not None and info.get("redirect"):
            self.touched.add(info["redirect"])
            return info["redirect"]
        if info is None:
            self.object_rows[oid] = {
                "id": oid, "workspace_id": self.ws, "object_type_id": type_id, "key_value": key[:300],
                "title": title[:400], "properties": {}, "conflicts": [], "status": "active", "version": 0,
                "source_count": 0, "is_stub": stub, "created_at": T.now(), "updated_at": T.now()}
            self.known[oid] = {"is_stub": stub, "exists": True}
            self.created.add(oid)
            self.stats["stubs_created" if stub else "objects_created"] += 1
        elif info["is_stub"] and not stub:
            if oid in self.object_rows:
                self.object_rows[oid]["is_stub"] = False
            else:
                self.enriched.append(oid)
            info["is_stub"] = False
            self.stats["stubs_enriched"] += 1
        self.touched.add(oid)
        return oid

    def link(self, link_type_id: str, src: str, tgt: str, evidence: dict) -> None:
        if src == tgt:
            return
        key = (link_type_id, src, tgt)
        row = self.link_rows.setdefault(key, {"evidence": []})
        if len(row["evidence"]) < (200 if evidence.pop("dated", False) else 20):
            row["evidence"].append(evidence)

    def flush(self, links: bool = True) -> None:
        """Write what is waiting. Objects go first, because records, evidence and links point to them.

        Links keep collecting evidence until the end of a table, so they are written once, not per batch.
        """
        new = list(self.object_rows.values())
        versions = self._settle()
        bulk.insert(self.conn, T.objects, new)
        bulk.insert(self.conn, T.object_versions, versions)
        for i in range(0, len(self.enriched), 500):
            self.conn.execute(T.objects.update().where(T.objects.c.id.in_(self.enriched[i:i + 500])).values(is_stub=False))
            self.conn.execute(T.object_described.insert(), [
                {"id": T.new_id("od"), "object_id": x, "since": T.now()} for x in self.enriched[i:i + 500]])
        self.object_rows, self.enriched = {}, []
        bulk.insert(self.conn, T.records, self.record_rows)
        bulk.insert(self.conn, T.value_periods, self.period_rows)
        bulk.insert(self.conn, T.assertions, self.assertion_rows)
        if links and self.link_rows:
            # Found by their ends, not their id: a merge can have moved a link onto these objects.
            sources = sorted(src for src in {src for _, src, _ in self.link_rows} if src not in self.created or src in self.linked)
            existing = {}
            for i in range(0, len(sources), 500):
                for r in self.conn.execute(sa.select(T.links).where(T.links.c.source_id.in_(sources[i:i + 500]))):
                    existing[(r.link_type_id, r.source_id, r.target_id)] = r
            inserts: list[dict] = []
            updates: list[dict] = []
            # A link to an object that a person deleted waits, and comes with it if the deletion is undone.
            gone = set(self.conn.execute(sa.select(T.objects.c.id).where(
                T.objects.c.workspace_id == self.ws, T.objects.c.status == "deleted")).scalars())
            for (lt, src, tgt), row in self.link_rows.items():
                state = "dormant" if src in gone or tgt in gone else "active"
                old = existing.get((lt, src, tgt))
                if old is not None:
                    seen = {json.dumps(e, sort_keys=True) for e in old.evidence}
                    merged = old.evidence + [e for e in row["evidence"] if json.dumps(e, sort_keys=True) not in seen]
                    if len(merged) != len(old.evidence) or old.status == "removed":
                        updates.append({"id": old.id, "evidence": jsonable(merged[:200]), "updated_at": T.now(),
                                        "status": state if old.status == "removed" else old.status})
                    continue
                inserts.append({"id": f"lnk_{_h(lt, src, tgt)}", "workspace_id": self.ws, "link_type_id": lt, "source_id": src,
                                "target_id": tgt, "status": state, "evidence": jsonable(row["evidence"]),
                                "job_id": self.job_id, "created_at": T.now(), "updated_at": T.now()})
            bulk.insert(self.conn, T.links, inserts)
            self.linked.update(src for _, src, _ in self.link_rows)
            if updates:
                back = {r.id for r in existing.values() if r.status == "removed"}
                link_history.changing_ids(self.conn, [u["id"] for u in updates if u["id"] in back])
                link_history.changing_ids(self.conn, [u["id"] for u in updates if u["id"] not in back], adding=True)
                bulk.update(self.conn, T.links, updates)
            self.stats["links_created"] += len(inserts)
        self.record_rows, self.assertion_rows, self.period_rows = [], [], []
        if len(self.said) > KNOWN_AT_ONCE:  # so that a file about many known objects does not need more memory
            self.compare()

    def _settle(self) -> list[dict]:
        """Give new objects about which only one row speaks their properties now, so that they are written once and not read
        again. Whatever takes more thought, such as two values for one property, is left to ``recompute_objects``."""
        rules, versions = self.rules, []
        if rules is None or not self.alone:
            return versions
        told: dict[str, list[dict]] = defaultdict(list)
        for a in self.assertion_rows:
            if a["object_id"] in self.object_rows and a["object_id"] in self.alone:
                told[a["object_id"]].append(a)
        for oid, rows in told.items():
            obj = self.object_rows[oid]
            if rules.groups.get(obj["object_type_id"]):
                continue
            props: dict = {}
            for a in rows:
                if a["value"] is None:
                    props.setdefault(a["property"], None)
                elif props.get(a["property"]) is None:
                    props[a["property"]] = a["value"]
                else:
                    break
            else:
                changed = {k: {"from": None, "to": v} for k, v in props.items() if v is not None}
                if not changed:
                    continue
                obj.update(properties=props, version=1, source_count=1, title=rules.title(
                    obj["object_type_id"], obj["title"], obj["is_stub"], props)[:400])
                versions.append({"id": T.row_id("ver"), "workspace_id": self.ws, "object_id": oid, "version": 1, "properties": props,
                                 "changed": changed, "job_id": self.job_id, "reason": f"ingested {self.filename}", "created_at": T.now()})
                self.settled.add(oid)
        return versions

    def follow(self, rules: Rules | None) -> None:
        """Work records out by these rules from now on. A table can give its type a title that it did not have, and then what was
        compared before says nothing about how those records are called now."""
        if self.rules is not None and (rules is None or any(rules.of(t) != self.rules.of(t) for t in self.rules.type_props)):
            self.differs |= self.same
            self.same = set()
        self.rules = rules

    def compare(self) -> None:
        """Note which known objects already show all that this file says about them. They stay as they are. Working one out reads
        every value ever read for it, and a customer has one for each invoice."""
        rules, said = self.rules, self.said
        self.said = {}
        if rules is None:
            return
        ids, o = sorted(said.keys() - self.differs), T.objects.c
        agree: set[str] = set()
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            joined = set(self.conn.execute(sa.select(T.merges.c.survivor_id).where(T.merges.c.survivor_id.in_(chunk),
                                                                                  T.merges.c.undone_at.is_(None))).scalars())
            for r in self.conn.execute(sa.select(o.id, o.object_type_id, o.title, o.is_stub, o.status, o.properties, o.conflicts)
                                       .where(o.id.in_(chunk))):
                if (r.status == "active" and not r.conflicts and r.id not in joined and not rules.groups.get(r.object_type_id)
                        and all(p in r.properties and values <= {_NOTHING, _exact(r.properties[p])} for p, values in said[r.id].items())
                        and rules.title(r.object_type_id, r.title, r.is_stub, r.properties)[:400] == r.title):
                    agree.add(r.id)
        self.differs.update(oid for oid in ids if oid not in agree)
        self.same = (self.same | agree) - self.differs


def _exact(value: Any) -> str:
    return json.dumps(value, sort_keys=True)  # 1 and True are the same to Python


_NOTHING = _exact(None)


def _assert(w: GraphWriter, oid: str, prop: str, value, record_id: str | None, column: str | None,
            transform: str, location: dict) -> None:
    value = jsonable(value)
    if w.rules is not None and oid not in w.created and oid not in w.differs:
        w.said.setdefault(oid, {}).setdefault(prop, set()).add(_exact(value))
    w.assertion_rows.append({
        "id": T.row_id("as"), "workspace_id": w.ws, "object_id": oid, "original_object_id": oid,
        "property": prop, "value": value, "record_id": record_id, "file_id": w.file_id,
        "source_column": column, "transform": transform, "location": location, "active": True,
        "job_id": w.job_id, "created_at": T.now()})


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

def _existing_concepts(conn: Connection, ws: str) -> set[str]:
    return set(conn.execute(sa.select(T.object_types.c.concept).where(T.object_types.c.workspace_id == ws)).scalars())


def _kept_counts(conn: Connection, ws: str, columns: set[str]) -> dict[str, set[str]]:
    """For a column that only counts rows, the types that have it as a property since before such a column was left out."""
    m, t = T.mappings.c, T.object_types.c
    out: dict[str, set[str]] = {}
    for column, concept in conn.execute(sa.select(m.source_column, t.concept).join(T.object_types, t.id == m.object_type_id).where(
            m.workspace_id == ws, m.kind == "property", m.source_column.in_([c for c in columns if may_count(c)])).distinct()):
        out.setdefault(column, set()).add(concept)
    return out


def _resolve_owner_object(conn: Connection, ws: str, owner_id: str) -> str:
    """Follow merges so evidence for a merged-away identity lands on the survivor."""
    seen = set()
    current = owner_id
    while current not in seen:
        seen.add(current)
        nxt = conn.execute(sa.select(T.objects.c.merged_into).where(T.objects.c.id == current)).scalar()
        if not nxt:
            return current
        current = nxt
    return current


def _holds(had: dict, now: dict) -> list[str]:
    """What a property was seen to hold before and the newest table does not show."""
    return sorted(k for k in {*(had.get("semantic") or ())} - {*(now.get("semantic") or ())} if k.startswith("holds:"))


def _note_content(conn: Connection, type_id: str, read: list[dict]) -> None:
    """Keep on each property what any table showed that it holds, so a security label covers it from now on."""
    t = T.object_types.c
    held = conn.execute(sa.select(t.properties).where(t.id == type_id)).scalar_one()
    names = current_names(held)
    now = {names.get(p["name"], p["name"]): p for p in read}
    after = [{**p, "semantic": [*(p.get("semantic") or ()), *more]} if (more := _holds(now.get(p["name"], {}), p)) else p for p in held]
    if after != held:
        conn.execute(T.object_types.update().where(t.id == type_id).values(updated_at=T.now(), properties=after))


_WIDER = {("integer", "decimal"), ("date", "datetime")}
_TYPED = {"integer", "decimal", "date", "datetime", "boolean"}


def _better_kinds(conn: Connection, ws: str, type_id: str, read: list[dict]) -> None:
    """A property first read as text is a number or a date once no table in use has it as text.
    One that a person wrote down keeps its kind."""
    ot, m, d, f = T.object_types.c, T.mappings.c, T.datasets.c, T.files.c
    type_name, held = conn.execute(sa.select(ot.name, ot.properties).where(ot.id == type_id)).one()
    names, declared = current_names(held), {p["name"] for p in held if p.get("declared")}
    now = {n: p for p in read if (n := names.get(p["name"], p["name"])) not in declared}
    kinds = {n: p["type"] for n, p in now.items()}
    wider = {p["name"] for p in held if (p.get("type"), kinds.get(p["name"])) in _WIDER}
    typed = {p["name"] for p in held if p.get("type") in ("text", "mixed") and p.get("sources")
             and kinds.get(p["name"]) in _TYPED}
    if typed:
        for name, kind, column, columns in conn.execute(sa.select(m.property_name, m.kind, m.source_column, d.columns).join(
                T.datasets, d.id == m.dataset_id).join(T.files, f.id == d.file_id).where(
                m.workspace_id == ws, m.object_type_id == type_id, m.property_name.in_(typed),
                f.deleted_at.is_(None), f.status != "SUPERSEDED")):
            other = "text" if kind == "link" else {c["name"]: c["type"] for c in columns}.get(column, "text")
            if (kinds[name], other) in _WIDER:
                kinds[name] = other
            elif other not in (kinds[name], "empty") and (other, kinds[name]) not in _WIDER:
                typed.discard(name)
    if wider | typed:
        conn.execute(T.object_types.update().where(ot.id == type_id).values(updated_at=T.now(), properties=jsonable([
            {**p, "type": kinds[p["name"]], "semantic": [*now[p["name"]].get("semantic", []), *_holds(p, now[p["name"]])]}
            if p["name"] in wider | typed else p for p in held])))
        _record_ontology_change(conn, ws, {"op": "change_property_types", "type": type_name,
                                           "properties": sorted(wider | typed)})


def ingest_table(w: GraphWriter, table: Table, kind_profiles: dict[str, dict], plan: TablePlan,
                 dataset_id: str, replaces: str | None = None) -> set[str]:
    """``replaces`` is the older version of this file. Returns the objects that it no longer says something about."""
    conn, ws = w.conn, w.ws
    kinds = {c: p["type"] for c, p in kind_profiles.items()} | plan.kinds
    # The table keeps such a cell as it is written. Only the property holds its values one by one.
    several = {c: [lists.read(r.get(c), k) for r in table.rows] for c, k in plan.kinds.items() if lists.element(k)}
    for c, held in several.items():
        found = {f"holds:{k}" for k in content.by_groups([v for v in held if v], plan.kinds[c])}
        kind_profiles = {**kind_profiles, c: {**kind_profiles[c], "semantic": sorted({*kind_profiles[c].get("semantic", []), *found})}}
    props = []
    for m in plan.mappings:
        if m.kind in ("key", "property"):
            props.append({"name": m.property_name, "type": kinds.get(m.column, "text"), "sources": [m.column],
                          "semantic": kind_profiles[m.column].get("semantic", [])})
    type_id = ensure_object_type(
        conn, ws, plan.concept, key_property=next((m.property_name for m in plan.mappings if m.kind == "key"), None),
        title_property=property_name(plan.title_column) if plan.title_column else None, properties=props,
        origin="discovered", description=f"Discovered from {table.name}")
    _better_kinds(conn, ws, type_id, props)
    _note_content(conn, type_id, props)
    conn.execute(T.datasets.update().where(T.datasets.c.id == dataset_id).values(object_type_id=type_id))

    link_targets: dict[str, tuple[str, str]] = {}  # by column, as two can lead to the same type
    for m in plan.mappings:
        if m.kind == "link":
            tprops = [{"name": m.property_name, "type": "text", "sources": [m.column],
                       "semantic": [k for k in kind_profiles[m.column].get("semantic", []) if k.startswith("holds:")]}]
            tgt = ensure_object_type(conn, ws, m.concept, key_property=m.property_name, title_property=None,
                                     properties=tprops, origin="referenced",
                                     description=f"Referenced by {m.column} in {table.name}")
            _note_content(conn, tgt, tprops)
            lt = plan.links.get(m.column) or ensure_link_type(conn, ws, type_id, tgt, m.column, f"{pascal(plan.concept)} → {pascal(m.concept)}",
                                                              m.rationale)
            link_targets[m.column] = (tgt, lt)
        elif m.kind == "linked_property":
            told = [{"name": m.property_name, "type": kinds.get(m.column, "text"), "sources": [m.column],
                     "semantic": kind_profiles[m.column].get("semantic", [])}]
            _note_content(conn, ensure_object_type(conn, ws, m.concept, key_property=None, properties=told, origin="referenced",
                                                   title_property=plan.linked_titles.get(m.concept)), told)

    # A column whose property was renamed feeds the property under its new name.
    now_held = {tid: props for tid, props in conn.execute(sa.select(
        T.object_types.c.id, T.object_types.c.properties).where(
        T.object_types.c.id.in_({type_id_for(ws, m.concept) for m in plan.mappings})))}
    named = {tid: current_names(props) for tid, props in now_held.items()}
    mapped = set()
    code_links = set()  # columns that link to a record by a code of digits, which its key property holds as a text
    for m in plan.mappings:
        m.property_name = named.get(type_id_for(ws, m.concept), {}).get(m.property_name, m.property_name)
        link_type_id = link_targets.get(m.column, (None, None))[1] if m.kind == "link" else None
        if m.kind == "link" and any(p["name"] == m.property_name and p.get("type") == "text" for p in now_held.get(type_id_for(ws, m.concept), ())) \
                and is_code(m.column, [r.get(m.column) for r in table.rows], True):
            code_links.add(m.column)
        mapped.add((m.column, m.kind, type_id_for(ws, m.concept), m.property_name, link_type_id, m.transform))
        conn.execute(T.mappings.insert().values(
            id=T.new_id("map"), workspace_id=ws, dataset_id=dataset_id, source_column=m.column, kind=m.kind,
            object_type_id=type_id_for(ws, m.concept), property_name=m.property_name, link_type_id=link_type_id,
            transform=m.transform, rationale=m.rationale, evidence=jsonable(m.evidence), status="auto_approved",
            created_at=T.now()))

    # Preload identities touched by this table in one round trip per type.
    own_keys: set[str] = set()
    month_first = {c for c, p in kind_profiles.items() if p.get("day_month") == "month"}
    marks = {c: p.get("mark") for c, p in kind_profiles.items()}
    normalized_rows = [{c: normalize_value(v, kinds.get(c, "text"), c in month_first, marks.get(c)) for c, v in row.items()}
                       for row in table.rows]
    # A row without a key is known by what it says. 18% is read as 0.18 or as text depending on the rest of its column, so
    # it is known by its text, or the same row in another file would be another object.
    said = {c for c, m in marks.items() if m and m != CODE}
    row_keys = [normalize_key(row.get(plan.key_column)) if plan.key_column else
                "row:" + _h(json.dumps(jsonable({c: v for c, v in normalized.items() if c not in plan.counted}
                                                | {c: normalize_value(row.get(c), "text") for c in said}),
                                       sort_keys=True), n=16)
                for row, normalized in zip(table.rows, normalized_rows)]
    repeated = 0
    if not plan.key_column:  # two order lines can be the same and both count, so the second gets a number
        seen: Counter[str | None] = Counter()
        for i, k in enumerate(row_keys):
            seen[k] += 1
            if seen[k] > 1:
                repeated += 1
                row_keys[i] = f"{k}#{seen[k]}"
    same: set[int] = set()
    withdrawn: set[str] = set()
    if replaces:
        carried = carry.unchanged(conn, replaces, table, plan, kind_profiles, row_keys, mapped, w.job_id, w.file_id, w.filename,
                                  dataset_id, jsonable)
        same, w.file_id, dataset_id, w.stayed = carried.same, carried.file_id, carried.dataset_id, carried.stayed
        w.stats["rows_unchanged"] += len(same)
        withdrawn = withdraw_file(conn, ws, carried.old_id)
    ref_keys: dict[str, set[str]] = defaultdict(set)
    own_keys.update(k for i, k in enumerate(row_keys) if k and i not in same)
    for i, row in enumerate(table.rows):
        if i in same:
            continue
        for m in plan.mappings:
            if m.kind == "link":
                k = normalize_key(row.get(m.column))
                if k:
                    ref_keys[m.concept].add(k)
    w.preload(type_id, own_keys)
    for concept, keys in ref_keys.items():
        w.preload(type_id_for(ws, concept), keys)

    w.follow(Rules.load(conn, ws) if w.quick else None)
    if w.quick and w.settles:
        # A key that two rows share, or that another row points to, has more said about it later.
        elsewhere = ref_keys.get(plan.concept, set())
        w.alone = {object_id_for(ws, type_id, k) for k, n in Counter(k for k in row_keys if k).items() if n == 1 and k not in elsewhere}

    day = None if plan.period else day_sheets.starts(table)
    if day:
        day_sheets.note(conn, ws, dataset_id, w.file_id, table, day)
    title_col = plan.title_column
    if title_col and View.load(conn, ws).hides(type_id, property_name(title_col)):
        title_col = None  # everyone sees a title, so the key is the name
    missing_keys = 0
    for idx, (row, loc) in enumerate(zip(table.rows, table.locations), start=1):
        if idx - 1 in same:
            continue
        normalized, key = normalized_rows[idx - 1], row_keys[idx - 1]
        rec_id = T.row_id("rec")
        location = jsonable({"file": w.filename, **loc})  # one for the row and all it says
        oid = None
        if key:
            raw_title = row.get(title_col) if title_col else None
            title = str(raw_title).strip() if raw_title not in (None, "") else str(row.get(plan.key_column) or key)
            oid = w.object(type_id, key, title, stub=False)
        else:
            missing_keys += 1
        w.record_rows.append({"id": rec_id, "workspace_id": ws, "dataset_id": dataset_id, "file_id": w.file_id,
                              "row_number": idx, "location": location, "data": jsonable(row),
                              "normalized": jsonable(normalized), "object_id": oid, "job_id": w.job_id,
                              "created_at": T.now()})
        if (plan.period or day) and oid:
            start, end = (V.day(normalized.get(c)) if c else None for c in plan.period) if plan.period else (day, None)
            w.period_rows.append({"record_id": rec_id, "workspace_id": ws, "file_id": w.file_id, "object_id": oid,
                                  "valid_from": start, "valid_to": end, "due": V.next_change(start, end, V.today())})
        linked_objects: dict[str | None, str] = {}  # by the column that links to it
        for m in plan.mappings:
            if m.kind == "link":
                tkey = normalize_key(row.get(m.column))
                if not tkey:
                    continue
                tgt_type, lt = link_targets[m.column]
                tid = w.object(tgt_type, tkey, str(row.get(m.column)).strip(), stub=True)
                linked_objects[m.column] = tid
                _assert(w, tid, m.property_name, normalize_value(row.get(m.column), "text", mark=CODE if m.column in code_links else None), rec_id, m.column,
                        "normalize_key", location)
                if oid:
                    w.link(lt, oid, tid, {"file_id": w.file_id, "record_id": rec_id, "column": m.column,
                                          "location": location, **({"dated": True} if plan.period or day else {})})
        if oid:
            for m in plan.mappings:
                if m.kind in ("key", "property"):
                    _assert(w, oid, m.property_name, several[m.column][idx - 1] if m.column in several else normalized.get(m.column), rec_id, m.column, m.transform, location)
        for m in plan.mappings:
            if m.kind == "linked_property" and m.through in linked_objects:
                _assert(w, linked_objects[m.through], m.property_name,
                        several[m.column][idx - 1] if m.column in several else normalized.get(m.column), rec_id, m.column,
                        m.transform, location)
        if len(w.record_rows) >= ROWS_AT_ONCE:
            w.flush(links=False)
    w.stats["rows"] += len(table.rows)
    w.stats["rows_without_key"] += missing_keys
    w.flush()
    if not plan.key_column:
        _tell_of_same_rows(conn, ws, dataset_id, repeated)
        if twice := [] if day else _same_month(conn, ws, dataset_id):
            _tell(conn, dataset_id, twice)
    if day and (twice := _same_day(conn, ws, dataset_id)):
        _tell(conn, dataset_id, twice)
    return withdrawn


def _tell(conn: Connection, dataset_id: str, told: list[dict]) -> None:
    had = conn.execute(sa.select(T.datasets.c.quality).where(T.datasets.c.id == dataset_id)).scalar_one()
    conn.execute(T.datasets.update().where(T.datasets.c.id == dataset_id).values(quality=[*(had or []), *told]))


def _same_day(conn: Connection, ws: str, dataset_id: str) -> list[dict]:
    n = day_sheets.other_members(conn, ws, dataset_id)
    return [{"severity": "warning", "column": None, "code": "SAME_DAY_TWICE",
             "message": f"Another list of this kind is for the same day, and {n} record(s) are in only one of the two. Both lists "
                        "count. If one was sent to correct the other, delete the older file"}] if n else []


def _same_month(conn: Connection, ws: str, dataset_id: str) -> list[dict]:
    n = month_sheets.other_numbers(conn, ws, dataset_id)
    return [{"severity": "warning", "column": None, "code": "SAME_MONTH_TWICE",
             "message": f"Another file has {n} of these row(s) for the same month with other numbers, and both count. If one was sent to "
                        "correct the other, delete the older file"}] if n else []


def _tell_of_same_rows(conn: Connection, ws: str, dataset_id: str, repeated: int) -> None:
    """Rows without a key are told apart by what they say. Tell the owner where that decides what is counted."""
    mine, other, f = T.records.c, T.records.alias("other"), T.files.c
    elsewhere = conn.execute(sa.select(sa.func.count(sa.distinct(mine.object_id))).where(
        mine.dataset_id == dataset_id, sa.exists().where(
            other.c.object_id == mine.object_id, other.c.dataset_id != dataset_id,
            other.c.file_id == f.id, f.deleted_at.is_(None), f.status != "SUPERSEDED").correlate(T.records))).scalar_one()
    told = []
    if repeated:
        told.append({"severity": "warning", "column": None, "code": "REPEATED_ROWS",
                     "message": f"{repeated} row(s) are the same as an earlier row of this table. Each one is counted. "
                                "If they are there by mistake, take them out and load the file again"})
    if elsewhere:
        told.append({"severity": "warning", "column": None, "code": "ROWS_ALREADY_LOADED",
                     "message": f"{elsewhere} row(s) are the same as rows of another table or file, and are counted once. "
                                "If they are separate, add a column that tells them apart, such as a line number"})
    if told:
        _tell(conn, dataset_id, told)


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------

_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-_/.]{1,60}[A-Za-z0-9]|[A-Za-z0-9]{2}")


def mention_index(conn: Connection, ws: str, only_ids: set[str] | None = None) -> tuple[dict, list]:
    """Keys that are distinctive enough to find in free text, and multi-word titles."""
    q = sa.select(T.objects.c.id, T.objects.c.key_value, T.objects.c.title, T.objects.c.object_type_id).where(
        T.objects.c.workspace_id == ws, T.objects.c.status == "active",
        T.objects.c.object_type_id != type_id_for(ws, DOCUMENT_CONCEPT))
    keys: dict[str, list] = defaultdict(list)
    titles: list = []
    for r in conn.execute(q):
        if only_ids is not None and r.id not in only_ids:
            continue
        k = r.key_value
        if len(k) >= 3 and (re.search(r"\d", k) and re.search(r"[a-z]", k) or (k.isdigit() and len(k) >= 4)
                            or (len(k) >= 6 and not k.isalpha())):
            keys[k].append((r.id, r.object_type_id))
        t = (r.title or "").strip()
        if len(t.split()) >= 2 and len(t) >= 6 and t.casefold() != k:
            titles.append((t, r.id, r.object_type_id))
    return keys, titles[:3000]


def find_mentions(text: str, keys: dict, titles: list) -> list[tuple[str, str, str]]:
    found = []
    seen = set()
    for tok in _TOKEN.findall(text):
        k = tok.casefold().strip(".")
        for oid, tid in keys.get(k, ()):
            if oid not in seen:
                seen.add(oid)
                found.append((oid, tid, tok))
    low = text.casefold()
    for title, oid, tid in titles:
        if oid in seen:
            continue
        pos = low.find(title.casefold())
        if pos >= 0:
            before = low[pos - 1] if pos > 0 else " "
            after = low[pos + len(title)] if pos + len(title) < len(low) else " "
            if not before.isalnum() and not after.isalnum():
                seen.add(oid)
                found.append((oid, tid, title))
    return found


def link_mentions(conn: Connection, ws: str, doc_blocks: list[tuple[str, str, dict, str]], keys: dict,
                  titles: list, job_id: str) -> int:
    """doc_blocks: (document object id, file id, location, text). Returns links created."""
    doc_type = type_id_for(ws, DOCUMENT_CONCEPT)
    w = GraphWriter(conn, ws, job_id, "", "")
    for doc_oid, file_id, loc, text in doc_blocks:
        for oid, tid, matched in find_mentions(text, keys, titles):
            lt = ensure_link_type(conn, ws, doc_type, tid, "mentions", "Document mentions " + _type_name(conn, tid),
                                  "The document text contains this object's identifier or full name")
            i = max(text.find(matched), 0)
            snippet = text[max(0, i - 80): i + len(matched) + 80]
            w.link(lt, doc_oid, oid, {"file_id": file_id, "location": loc, "matched": matched, "snippet": snippet})
    w.flush()
    return w.stats["links_created"]


def _type_name(conn: Connection, tid: str) -> str:
    return conn.execute(sa.select(T.object_types.c.name).where(T.object_types.c.id == tid)).scalar() or "Object"


def ingest_document(w: GraphWriter, extraction: Extraction, file_row) -> str:
    conn, ws = w.conn, w.ws
    meta = extraction.metadata
    props = [{"name": n, "type": t, "sources": ["document metadata"]} for n, t in
             [("filename", "text"), ("format", "text"), ("classification", "text"), ("pages", "integer"),
              ("title", "text"), ("author", "text"), ("wordCount", "integer"), ("sha256", "text")]]
    type_id = ensure_object_type(conn, ws, DOCUMENT_CONCEPT, key_property="filename", title_property="title",
                                 properties=props, origin="system", description="Uploaded documents")
    key = normalize_key(file_row.filename) or file_row.id
    oid = w.object(type_id, key, meta.get("title") or file_row.filename, stub=False)
    words = sum(len(b.text.split()) for b in extraction.blocks)
    loc = {"file": file_row.filename}
    values = {"filename": file_row.filename, "format": file_row.format,
              "classification": meta.get("classification"), "pages": meta.get("pages"),
              "title": meta.get("title"), "author": meta.get("author"), "wordCount": words,
              "sha256": file_row.sha256}
    for k, v in values.items():
        _assert(w, oid, k, v, None, None, "document_metadata", loc)
    blocks = []
    for b in extraction.blocks:
        blocks.append({"id": T.new_id("blk"), "workspace_id": ws, "file_id": w.file_id, "object_id": oid,
                       "location": jsonable(b.location), "text": b.text[:20000], "created_at": T.now()})
    for i in range(0, len(blocks), 1000):
        conn.execute(T.doc_blocks.insert(), blocks[i:i + 1000])
    w.flush()
    keys, titles = mention_index(conn, ws)
    created = link_mentions(conn, ws, [(oid, w.file_id, b.location, b.text) for b in extraction.blocks],
                            keys, titles, w.job_id)
    w.stats["mentions_linked"] += created
    w.stats["links_created"] += created
    w.stats["text_blocks"] += len(extraction.blocks)
    return oid


# ---------------------------------------------------------------------------
# Property recomputation, conflicts and duplicate suggestions
# ---------------------------------------------------------------------------

def earlier_file(conn: Connection, ws: str, name: str, sha256: str) -> tuple[sa.Row | None, sa.Row | None]:
    """The file that already holds this exact content, and the file of the same name that a new one replaces."""
    f = T.files.c
    here = sa.select(f.id, f.filename, f.created_at).where(f.workspace_id == ws, f.deleted_at.is_(None))
    same = conn.execute(here.where(f.sha256 == sha256, f.status.notin_(
        ["FAILED", "CANCELLED", "HELD", "CREATED", "UPLOADED", "DUPLICATE", "SUPERSEDED"]))).first()  # going back to an earlier version is a change
    replaced = conn.execute(here.where(f.filename == name, f.duplicate_of.is_(None), f.status.in_(LOADED)).order_by(f.created_at.desc())).first()
    return same, replaced


def in_graph(f: Any) -> sa.ColumnElement[bool]:
    """Whether the graph holds what a file says, also while it waits to be read again."""
    return sa.and_(f.deleted_at.is_(None), f.status != "SUPERSEDED", sa.exists().where(T.datasets.c.file_id == f.id))


def _was_held(f: Any) -> sa.ColumnElement[bool]:
    return sa.exists().where(T.jobs.c.file_id == f.id, T.jobs.c.state == "HELD")


def _waited(conn: Connection, file_id: str) -> bool:
    """Whether a check held this file and it was never loaded, whatever became of it since."""
    f = T.files.c
    return conn.execute(sa.select(f.id).where(f.id == file_id, _was_held(f), ~sa.exists().where(T.datasets.c.file_id == f.id))).first() is not None


def came_too_late(conn: Connection, ws: str, file: Any, on_its_way: bool = False) -> bool:
    """Whether a file that was held has a newer version in the graph, or ``on_its_way``. Loading it would put older values over newer ones."""
    f = T.files.c
    there = sa.or_(in_graph(f), f.status.in_([*ACTIVE_STATES, "STORED"])) if on_its_way else in_graph(f)
    return _waited(conn, file.id) and conn.execute(sa.select(f.id).where(
        f.workspace_id == ws, f.filename == file.filename, f.deleted_at.is_(None), f.id != file.id, f.created_at > file.created_at, there).limit(1)).first() is not None


def replaces(conn: Connection, ws: str, file: Any) -> list[str]:
    """The versions that step back for this file, the newest last.

    That was settled when its upload began. A held file can be loaded long after that, so what it replaces is settled when it
    is loaded, and so is whether it is itself replaced by a version whose upload began before that."""
    f = T.files.c
    earlier = sa.select(f.id).where(f.workspace_id == ws, f.filename == file.filename, f.duplicate_of.is_(None), f.id != file.id,
                                    f.created_at < file.created_at, in_graph(f)).order_by(f.created_at)
    if _waited(conn, file.id):
        return list(conn.execute(earlier).scalars())[-1:]
    first = [file.supersedes] if file.supersedes else []
    return first + [i for i in conn.execute(earlier.where(_was_held(f))).scalars() if i not in first]


def withdraw_file(conn: Connection, ws: str, file_id: str) -> set[str]:
    """Stop a file from supporting the graph: it was replaced, deleted or is being read again.

    Its values become inactive history. A link that only this file supported is removed, and one that a
    person, a document or another file also supports stays. One that a person removed ("cut") stays removed,
    also when the next version of the file states it again. Returns the objects to recompute; pass them as
    ``withdrawn`` so that those with no source left are retired.
    """
    touched = sorted(set(conn.execute(sa.select(T.assertions.c.object_id).where(
        T.assertions.c.workspace_id == ws, T.assertions.c.file_id == file_id)).scalars()))
    knowledge.file_replaced(conn, ws, file_id)
    conn.execute(T.value_periods.update().where(T.value_periods.c.file_id == file_id).values(due=None))  # kept for the past
    changed = []
    for i in range(0, len(touched), 500):
        for lk in conn.execute(sa.select(T.links.c.id, T.links.c.evidence, T.links.c.status).where(
                T.links.c.source_id.in_(touched[i:i + 500]), T.links.c.status != "removed")):
            kept = [e for e in lk.evidence if e.get("file_id") != file_id]
            if len(kept) != len(lk.evidence):
                changed.append({"id": lk.id, "evidence": kept, "status": lk.status if kept or lk.status == "cut" else "removed",
                                "updated_at": T.now()})
    if changed:
        link_history.changing_ids(conn, [c["id"] for c in changed])
        bulk.update(conn, T.links, changed)
    return set(touched)


def remove_file(conn: Connection, ws: str, file_id: str, reason: str) -> set[str]:
    """Delete what was read from a file and work out the graph again without it. The stored bytes are the caller's."""
    touched = withdraw_file(conn, ws, file_id)
    knowledge.file_forgotten(conn, file_id)
    link_history.file_forgotten(conn, ws, file_id)
    conn.execute(T.value_periods.delete().where(T.value_periods.c.file_id == file_id))
    day_sheets.forget(conn, file_id)
    conn.execute(T.assertions.delete().where(T.assertions.c.file_id == file_id))
    conn.execute(T.doc_blocks.delete().where(T.doc_blocks.c.file_id == file_id))
    conn.execute(T.records.delete().where(T.records.c.file_id == file_id))
    conn.execute(T.files.update().where(T.files.c.id == file_id).values(deleted_at=T.now(), status="DELETED"))
    touched |= {_resolve_owner_object(conn, ws, o) for o in day_sheets.settle(conn, ws)}
    recompute_objects(conn, ws, touched, None, reason, touched)
    value_links.tie(conn, ws, touched=touched, goal=True)
    tell_again(conn, ws)
    return touched


def retire(conn: Connection, ws: str, ids: set[str], status: str = "retired") -> None:
    """Hide objects that no source holds any more. Their history stays, and a new source brings them back.

    With the status "deleted" a person hid them, and only undoing that brings them back."""
    chunks = [sorted(ids)[i:i + 500] for i in range(0, len(ids), 500)]
    for c in chunks:
        conn.execute(T.objects.update().where(T.objects.c.id.in_(c)).values(status=status, updated_at=T.now()))
        # "dormant" links return with the object, unlike removed ones.
        theirs = (T.links.c.status == "active", sa.or_(T.links.c.source_id.in_(c), T.links.c.target_id.in_(c)))
        link_history.changing(conn, *theirs)
        conn.execute(T.links.update().where(*theirs).values(status="dormant", updated_at=T.now()))
    for task in conn.execute(sa.select(T.review_tasks.c.id, T.review_tasks.c.payload).where(
            T.review_tasks.c.workspace_id == ws, T.review_tasks.c.kind == "duplicate",
            T.review_tasks.c.status == "open")).all() if ids else []:
        if ids & set((task.payload or {}).get("object_ids") or []):
            conn.execute(T.review_tasks.update().where(T.review_tasks.c.id == task.id).values(
                status="superseded", resolved_at=T.now(), resolution={"reason": "no source holds one of these objects any more"
                                                                    if status == "retired" else "one of these objects was deleted"}))


def revive(conn: Connection, ids: set[str]) -> None:
    chunks = [sorted(ids)[i:i + 500] for i in range(0, len(ids), 500)]
    for c in chunks:
        conn.execute(T.objects.update().where(T.objects.c.id.in_(c)).values(status="active", updated_at=T.now()))
    living = sa.select(T.objects.c.id).where(T.objects.c.status == "active")
    for c in chunks:
        theirs = (T.links.c.status == "dormant", sa.or_(T.links.c.source_id.in_(c), T.links.c.target_id.in_(c)),
                  T.links.c.source_id.in_(living), T.links.c.target_id.in_(living))
        link_history.changing(conn, *theirs)
        conn.execute(T.links.update().where(*theirs).values(status="active", updated_at=T.now()))


def what_counts(conn: Connection, ws: str, said: sa.Select, ids: Sequence[str], identity: dict[str, set[str]],
                dated: bool | None = None) -> tuple[list, set[str], set[str]]:
    """The values that count for these records now, the one to show last, the ids of those that came with a merge, and of those
    among them that came with one of many."""
    rows = conn.execute(said.where(T.assertions.c.object_id.in_(ids), T.assertions.c.active.is_(True))
                        .order_by(T.assertions.c.created_at, T.assertions.c.id)).mappings().all()
    # Values that arrived through a person's merge decision are history for the survivor: its own
    # sources keep the displayed value, and identity aliases (key, title) are not raised as conflicts.
    merged_in: set[str] = set()
    quiet: set[str] = set()  # came with one of many merges, where a value that differs is no question either
    for undo in conn.execute(sa.select(T.merges.c.undo).where(T.merges.c.survivor_id.in_(ids),
                                                              T.merges.c.undone_at.is_(None))).scalars():
        merged_in.update((undo or {}).get("assertions", []))
        if (undo or {}).get("quiet"):
            quiet.update(undo["assertions"])
    rows = sorted(rows, key=lambda r: r["id"] not in merged_in)
    if V.in_use(conn, ws) if dated is None else dated:
        rows = V.true_rows(conn, rows, identity, V.today())
    return rows, merged_in, quiet


def recompute_objects(conn: Connection, ws: str, object_ids: set[str], job_id: str | None, reason: str,
                      withdrawn: set[str] | None = None, recount: bool = False) -> dict:
    """Derive each object's current properties from its active assertions.

    The most recent assertion wins as the displayed value. When active sources disagree, the
    object keeps a visible conflict and a review task is opened; nothing is discarded. An object in
    ``withdrawn`` with no active assertion left is retired, and a retired one that has some is active again.
    One that a person deleted stays as it is. ``recount`` is for a merge, which can change from how many files an object is made
    and nothing else: that is noted without a new version.
    """
    from . import together  # it builds on this module
    stats = {"objects_updated": 0, "conflicts": 0, "objects_retired": 0}
    leave: set[str] = set()
    back: set[str] = set()
    ids = sorted(object_ids)
    rules = Rules.load(conn, ws)
    type_props, groups = rules.type_props, rules.groups
    open_conflicts: dict[str, list] = defaultdict(list)
    for task in conn.execute(sa.select(T.review_tasks.c.id, T.review_tasks.c.payload).where(
            T.review_tasks.c.workspace_id == ws, T.review_tasks.c.kind == "conflict",
            T.review_tasks.c.status == "open")).all():
        open_conflicts[str((task.payload or {}).get("object_id"))].append(task)
    # Where a value stands is only looked at for a conflict, so it is not decoded for every value.
    said = sa.select(*(c for c in T.assertions.c if c.name != "location"), sa.cast(T.assertions.c.location, sa.Text).label("location"))
    names = dict(conn.execute(sa.select(T.files.c.id, T.files.c.filename).where(T.files.c.workspace_id == ws)).all())
    dated = V.in_use(conn, ws)
    updates: list[dict] = []
    counts: list[dict] = []  # only the number of sources is another one, which makes no new version
    versions: list[dict] = []
    for i in range(0, len(ids), 300):
        chunk = ids[i:i + 300]
        objs = {r.id: r for r in conn.execute(sa.select(T.objects).where(T.objects.c.id.in_(chunk)))}
        rows, merged_in, quiet = what_counts(conn, ws, said, chunk, {o.id: set() if o.key_value.startswith("row:") else {"name", *(p for p in type_props.get(o.object_type_id, ()) if p)}
                                                              for o in objs.values()}, dated)
        by_obj: dict[str, list] = defaultdict(list)
        for r in rows:
            by_obj[r["object_id"]].append(r)
        for oid in chunk:
            obj = objs.get(oid)
            if obj is None or obj.status == "deleted":  # worked out again when the deletion is undone
                continue
            if by_obj.get(oid):
                if obj.status == "retired":
                    back.add(oid)
            elif obj.status == "active" and withdrawn and oid in withdrawn:
                leave.add(oid)
            props: dict = {}
            values: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
            files = set()
            apart = {i for ps in groups.get(obj.object_type_id, ()) for i in together.left_out(by_obj.get(oid, []), ps)}
            for a in by_obj.get(oid, []):
                location = {} if a["file_id"] else json.loads(a["location"]) or {}
                source_ref = a["file_id"] or location.get("file") or location.get("source_file")
                if source_ref:
                    files.add(str(source_ref))
                if a["value"] is None:
                    props.setdefault(a["property"], None)
                    continue
                if a["id"] in apart:  # it is of another address, say, than the latest values
                    props.setdefault(a["property"], None)
                else:
                    props[a["property"]] = a["value"]
                # The same values in another order are no conflict.
                vkey = json.dumps(sorted(a["value"], key=str) if isinstance(a["value"], list) else a["value"], sort_keys=True, default=str)
                values[a["property"]][vkey].append({"file_id": a["file_id"],
                                                    "filename": names.get(a["file_id"]) or location.get("file"),
                                                    "location": a["location"], "assertion_id": a["id"]})
            tprops = type_props.get(obj.object_type_id, (None, None))
            identity = {"name", *(p for p in tprops if p)}
            conflicts = []
            for prop, variants in values.items():
                if aside := merged_in if prop in identity else quiet:
                    variants = {v: s for v, s in variants.items()
                                if not all(x["assertion_id"] in aside for x in s)}
                if len(variants) > 1:
                    conflicts.append({"property": prop, "values": [
                        {"value": json.loads(v), "sources": [{**x, "location": json.loads(x["location"])} for x in srcs[:5]]}
                        for v, srcs in variants.items()]})
            title = rules.title(obj.object_type_id, obj.title, obj.is_stub, props)
            changed = {k: {"from": obj.properties.get(k), "to": v} for k, v in props.items()
                       if obj.properties.get(k) != v}
            changed.update({k: {"from": v, "to": None} for k, v in obj.properties.items() if k not in props})
            if changed or conflicts != obj.conflicts or title != obj.title:
                version = obj.version + 1
                updates.append({"id": oid, "properties": jsonable(props), "conflicts": jsonable(conflicts),
                                "title": title[:400], "version": version, "source_count": len(files),
                                "updated_at": T.now()})
                if changed:
                    versions.append({"id": T.row_id("ver"), "workspace_id": ws, "object_id": oid, "version": version,
                                     "properties": jsonable(props), "changed": jsonable(changed), "job_id": job_id,
                                     "reason": reason, "created_at": T.now()})
                stats["objects_updated"] += 1
            elif recount and len(files) != obj.source_count:
                counts.append({"id": oid, "source_count": len(files)})
            live = {c["property"] for c in conflicts}
            for task in open_conflicts.get(oid, []):
                if (task.payload or {}).get("property") not in live:
                    conn.execute(T.review_tasks.update().where(T.review_tasks.c.id == task.id).values(
                        status="superseded", resolved_at=T.now(),
                        resolution=jsonable({"reason": f"no longer conflicting after {reason}"})))
            for c in conflicts:
                fp = f"conflict:{oid}:{c['property']}:{_h(json.dumps(c['values'], sort_keys=True, default=str), n=12)}"
                if _open_task(conn, ws, "conflict", fp, f"Conflicting {c['property']} for {title}",
                              {"object_id": oid, "property": c["property"], "values": c["values"]}):
                    stats["conflicts"] += 1
        if len(updates) >= 2000 or i + 300 >= len(ids):
            bulk.update(conn, T.objects, updates)
            bulk.update(conn, T.objects, counts)
            bulk.insert(conn, T.object_versions, versions)
            updates, counts, versions = [], [], []
    if leave:
        retire(conn, ws, leave)
    if back:
        revive(conn, back)
    if dated:
        for i in range(0, len(ids), 300):
            V.settle_links(conn, ids[i:i + 300])
    stats["objects_retired"] = len(leave)
    return stats


def _open_task(conn: Connection, ws: str, kind: str, fingerprint: str, title: str, payload: dict) -> bool:
    exists = conn.execute(sa.select(T.review_tasks.c.id).where(T.review_tasks.c.workspace_id == ws,
                                                               T.review_tasks.c.fingerprint == fingerprint)).first()
    if exists:
        return False
    conn.execute(T.review_tasks.insert().values(
        id=T.new_id("rv"), workspace_id=ws, kind=kind, status="open", title=title[:400], fingerprint=fingerprint,
        payload=jsonable(payload), created_at=T.now()))
    return True


def _distinctive_title(title: str, key: str) -> bool:
    """A title worth fuzzy-matching: has real words and is not just the identifier."""
    if title.strip().casefold() == key:
        return False
    title = latin(title)
    words = re.findall(r"[a-z]{3,}", title.casefold())
    letters = sum(ch.isalpha() for ch in title)
    return bool(words) and letters >= 0.5 * len(title.replace(" ", ""))


COMPARED_AT_ONCE = 20_000  # a type with more objects than this is compared after the file is loaded, by ``matching.look_one``
MANY_ROWS = 10             # in fewer rows without a key, names can come several times by chance
MAX_COMPARED = 5_000_000   # newest objects of a type that are compared with each other


LESS_LIKELY = "how duplicates of this type are found has changed"  # closes a suggestion that can come back


@dataclass(slots=True)
class Compared:
    """What is told about a record in a suggestion."""
    id: str
    title: str
    key_value: str


def _comparable(type_id: str) -> Any:
    o = T.objects.c
    return sa.and_(o.object_type_id == type_id, o.status == "active", o.is_stub.is_(False))


def comparable_rows(conn: Connection, type_id: str) -> Iterator[Any]:
    o = T.objects
    for r in conn.execute(sa.select(o.c.id, o.c.title, o.c.key_value, o.c.properties).where(_comparable(type_id))
                          .order_by(o.c.updated_at.desc()).limit(MAX_COMPARED).execution_options(yield_per=2_000)):
        if _distinctive_title(r.title, r.key_value):
            yield r


def named_after_others(conn: Connection, type_id: str) -> bool:
    """Lines of bills are called by their item, so most names come several times. Two lines for the same item are no duplicates."""
    o = T.objects.c
    of_them = conn.execute(sa.select(sa.func.count(), sa.func.count(o.title.distinct())).where(_comparable(type_id))).one()
    return of_them[0] >= MANY_ROWS and of_them[1] < of_them[0] / 2


def matcher(conn: Connection, type_id: str, key_property: str | None, tuning: Tuning) -> Matcher:
    """The records of a type, ready to be compared."""
    if key_property is None and not tuning.judge and named_after_others(conn, type_id):
        return Matcher([], tuning=tuning)
    return Matcher(((r.id, r.title, r.properties or {}) for r in comparable_rows(conn, type_id)),
                   ignore=[key_property] if key_property else [], tuning=tuning)


def ask_about_all(conn: Connection, ws: str, found: list[Match], again: bool = False, by: Iterable[str] = ()) -> int:
    """Ask about each pair whose records are still there. Some hundred at a time, as a long list can have 100,000 pairs."""
    o, asked = T.objects.c, 0
    for i in range(0, len(found), 400):
        some = found[i:i + 400]
        there = {r.id: Compared(r.id, r.title, r.key_value) for r in conn.execute(
            sa.select(o.id, o.title, o.key_value).where(o.id.in_({x for m in some for x in (m.a, m.b)}), o.status == "active"))}
        before = questions(conn, ws, [mark_of(m.a, m.b) for m in some])
        asked += sum(ask_about(conn, ws, there[m.a], there[m.b], m, again, before, sorted(by)) for m in some if m.a in there and m.b in there)
    return asked


def mark_of(a: str, b: str) -> str:
    return f"duplicate:{a}:{b}"


def questions(conn: Connection, ws: str, marks: list[str]) -> dict[str, Any]:
    """The questions about these pairs that were asked before."""
    r, out = T.review_tasks.c, {}
    for i in range(0, len(marks), 500):
        out.update({x.fingerprint: x for x in conn.execute(sa.select(r.id, r.fingerprint, r.status, r.resolution, r.payload).where(
            r.workspace_id == ws, r.fingerprint.in_(marks[i:i + 500])))})
    return out


def ask_about(conn: Connection, ws: str, a: Any, b: Any, m: Match, again: bool = False, asked: dict[str, Any] | None = None,
              by: list[str] | None = None) -> bool:
    """Ask a person whether two records are the same thing, unless somebody answered that. ``again`` also corrects an open question.
    ``asked`` holds what is there already, by ``mark_of``, for someone who asks about many pairs. ``by`` are the properties
    that a function of the owners read when it judged the pair: who may not see one of them does not see the pair here at all."""
    r, mark, title = T.review_tasks, mark_of(a.id, b.id), f"Possible duplicate: {a.title} / {b.title}"[:400]
    payload = jsonable({
        "object_ids": [a.id, b.id], "score": round(m.probability, 3), "shared_properties": [x.removeprefix("same:") for x in m.signs if x.startswith("same:")],
        "reasons": m.reasons, "method": "name and property evidence", "bits": round(m.bits, 2), "signs": m.signs,
        **({"judged": {"reason": m.judged, "by": by}} if by else {}),  # also when it said nothing, which tells something too
        "titles": {a.id: a.title, b.id: b.title}, "keys": {a.id: a.key_value, b.id: b.key_value}})
    there = (questions(conn, ws, [mark]) if asked is None else asked).get(mark)
    if there is None:
        insert = postgresql.insert if conn.dialect.name == "postgresql" else sqlite.insert
        return bool(conn.execute(insert(r).values(  # a file and a new look can find the same pair at the same time
            id=T.new_id("rv"), workspace_id=ws, kind="duplicate", status="open", title=title, fingerprint=mark, payload=payload,
            created_at=T.now()).on_conflict_do_nothing(index_elements=["workspace_id", "fingerprint"])).rowcount)
    back = there.status == "superseded" and (there.resolution or {}).get("reason") == LESS_LIKELY
    if back or again and there.status == "open" and there.payload != payload:
        conn.execute(r.update().where(r.c.id == there.id, r.c.status == there.status).values(
            status="open", title=title, payload=payload, resolution=None, resolved_at=None))
    return back


def suggest_duplicates(conn: Connection, ws: str, candidate_ids: set[str]) -> tuple[int, int]:
    """Flag likely duplicates among the given objects for human review. Never merges automatically.

    How many were flagged, and how many types are so large that they are compared later."""
    from .actions import ActionError  # these build on this module
    from .matching import look_soon, tuning
    t, o, listed = T.object_types, T.objects, sorted(candidate_ids)
    touched: set[str] = set()
    for i in range(0, len(listed), 500):
        touched.update(conn.execute(sa.select(o.c.object_type_id).distinct().where(o.c.id.in_(listed[i:i + 500]))).scalars())
    flagged = later = 0
    for tid, key_property in conn.execute(sa.select(t.c.id, t.c.key_property).where(t.c.workspace_id == ws).order_by(t.c.id)).all():
        if tid == type_id_for(ws, DOCUMENT_CONCEPT) or tid not in touched:
            continue
        if conn.execute(sa.select(sa.func.count()).select_from(o).where(_comparable(tid))).scalar_one() > COMPARED_AT_ONCE:
            look_soon(conn, ws, tid)
            later += 1
            continue
        try:
            settings = tuning(conn, ws, tid)
            found = matcher(conn, tid, key_property, settings).matches(candidate_ids)
        except ActionError:  # the function that judges pairs takes too long, or is not there. The look says so to the owners
            look_soon(conn, ws, tid)
            later += 1
            continue
        if not found and key_property is None and conn.execute(sa.select(T.review_tasks.c.id).where(
                T.review_tasks.c.workspace_id == ws, T.review_tasks.c.kind == "duplicate", T.review_tasks.c.status == "open").limit(1)).first() \
                and not settings.judge and named_after_others(conn, tid):
            look_soon(conn, ws, tid)  # which closes what was asked while there were too few records to tell
        flagged += ask_about_all(conn, ws, found, by=settings.judge.needs if settings.judge else ())
    return flagged, later


# ---------------------------------------------------------------------------
# Job execution
# ---------------------------------------------------------------------------

def _profiles(table: Table) -> dict[str, dict]:
    return {c: profile_column(c, [r.get(c) for r in table.rows]) for c in table.columns}


def _read_as(r: Any) -> str:
    """What the file calls a table, whatever name the owner gave the dataset."""
    stem = r.filename.rsplit(".", 1)[0]
    return r.name if not r.dataset_name else stem if r.name == r.dataset_name else f"{stem} / {r.source_part}"


def _tables_like(conn: Connection, ws: str, name: str, columns: set[str]) -> list[tuple[Any, str | None]]:
    """Earlier tables of the same kind with the same columns, latest first, each with the column that was its key."""
    d, f, m = T.datasets.c, T.files.c, T.mappings.c
    rows = conn.execute(sa.select(d.id, d.name, d.source_part, d.file_id, d.columns, f.filename, f.status, f.dataset_name).join(
        T.files, f.id == d.file_id).where(d.workspace_id == ws, d.kind == "table", f.deleted_at.is_(None)).order_by(
        d.created_at.desc(), d.id)).all()
    alike = [r for r in rows if {c["name"] for c in r.columns} == columns and table_concept(_read_as(r)) == table_concept(name)]
    keys: dict[str, str | None] = {}
    for i in range(0, len(alike), 500):
        for ds_id, kind, column in conn.execute(sa.select(m.dataset_id, m.kind, m.source_column).where(
                m.dataset_id.in_([a.id for a in alike[i:i + 500]]))):
            keys[ds_id] = column if kind == "key" else keys.get(ds_id)
    return [(r, keys[r.id]) for r in alike if r.id in keys]


def _repeats(p: dict) -> bool:
    return p.get("count", 0) > p.get("nulls", 0) and p.get("uniqueness", 1) < 0.98


def _repeats_before(conn: Connection, ws: str, t: Table) -> set[str]:
    """Columns that repeat in an earlier table like this one whose rows had no key."""
    ids = [r.id for r, key in _tables_like(conn, ws, t.name, set(t.columns)) if key is None]
    out: set[str] = set()
    for i in range(0, len(ids), 100):
        for profile in conn.execute(sa.select(T.datasets.c.profile).where(T.datasets.c.id.in_(ids[i:i + 100]))).scalars():
            out.update(c for c, p in (profile or {}).items() if _repeats(p))
    return out


def _read_with_a_key(conn: Connection, ws: str, name: str, profile: dict[str, dict], file_id: str) -> list[dict]:
    """This table has no key. Say so if an earlier one like it was read by a key that was only unique by chance."""
    was = sorted({r.filename for r, key in _tables_like(conn, ws, name, set(profile))
                  if key and _repeats(profile[key]) and not is_own_key(key, name)
                  and r.file_id != file_id and r.status not in ("SUPERSEDED", "DUPLICATE")})
    if not was:
        return []
    more = f" and {len(was) - 1} more" if len(was) > 1 else ""
    return [{"severity": "warning", "column": None, "code": "READ_DIFFERENTLY",
             "message": f"'{was[0]}'{more} has the same columns, but was read with a key that repeats here. "
                        "Reprocess it on the Uploads page, and both are read the same way"}]


def _known_by_content(conn: Connection, ws: str, file_id: str, concept: str) -> list[dict]:
    """In a table that is loaded again and again, a row without a key cannot be followed. Who set the pull up should know."""
    from .carry import PULLED
    j = T.jobs.c
    if conn.execute(sa.select(j.id).where(j.file_id == file_id, j.kind == PULLED).limit(1)).first() is None:
        return []
    was = conn.execute(sa.select(T.object_types.c.key_property).where(T.object_types.c.id == type_id_for(ws, concept))).scalar()
    return [{"severity": "warning", "column": None, "code": "NO_KEY",
             "message": "No column tells the rows apart, so a row that changes becomes a new record, without the history of the old one. "
                        + (f"So far {was} did, but it is missing here, or empty or the same in some rows" if was else
                           "If one does, choose it as the identity key of the type on the Ontology page")}]


def tell_again(conn: Connection, ws: str) -> None:
    """A file was read again or deleted. Take back what that puts right in the findings of other tables."""
    d, f = T.datasets.c, T.files.c
    for r in conn.execute(sa.select(d.id, d.name, d.file_id, d.source_part, d.quality, f.filename, f.dataset_name).join(
            T.files, f.id == d.file_id).where(d.workspace_id == ws, f.deleted_at.is_(None))).all():
        if any(q["code"] == "READ_DIFFERENTLY" for q in r.quality or []):
            profile = conn.execute(sa.select(d.profile).where(d.id == r.id)).scalar_one()
            now = [q for q in r.quality if q["code"] != "READ_DIFFERENTLY"] + _read_with_a_key(
                conn, ws, _read_as(r), profile, r.file_id)
            if now != r.quality:
                conn.execute(T.datasets.update().where(d.id == r.id).values(quality=now))
        for code, again in (("SAME_DAY_TWICE", _same_day), ("SAME_MONTH_TWICE", _same_month)):
            if any(q["code"] == code for q in r.quality or []):
                had = conn.execute(sa.select(d.quality).where(d.id == r.id)).scalar_one()
                now = [q for q in had if q["code"] != code] + again(conn, ws, r.id)
                if now != had:
                    conn.execute(T.datasets.update().where(d.id == r.id).values(quality=now))


def plan_tables(conn: Connection, ws: str, extraction: Extraction, profiles: list[dict[str, dict]],
                file_id: str | None = None) -> list[TablePlan]:
    """How each table maps to the ontology, knowing the types that exist and those of the tables before it."""
    from .combine import not_for_keys, plan_made
    from .modelling import Said, plan_own
    concepts, said = _existing_concepts(conn, ws), Said(conn, ws)
    plain = not_for_keys(conn, ws, file_id) if file_id else None  # None too if it was not made from other tables
    plans, kept = [], _kept_counts(conn, ws, {c for t in extraction.tables for c in t.columns})
    for t, prof in zip(extraction.tables, profiles):
        repeats = _repeats_before(conn, ws, t)
        hidden: set[str] = set()  # everyone sees a key, so a column that is hidden from some is none
        settled: set[str] = set()  # columns of codes that are read as their property holds them
        while True:
            known = None if t.about else said.known_column(t)
            plan = plan_table(t.name, t.columns, prof, concepts, rows=t.rows, repeats=repeats, plain=hidden, known=known, kept=kept, about=t.about) if plain is None \
                else plan_made(t, prof, concepts, repeats, plain | hidden, kept)
            if (said or said.view) and not t.about:  # what a person wrote down counts more than what the table looks like
                about = said.concept_of(t.name)
                if plain is None and ((key := said.key_column(t, prof)) or about != table_concept(t.name)):
                    plan = plan_own(t, prof, concepts, about, key, repeats, hidden, known, kept)
            if plan.key_column is not None and plan.key_column not in hidden and said.shows_key(plan):
                hidden.add(plan.key_column)
                continue
            said.one_name(plan)
            if said or said.view:
                said.follow(plan, prof, plain or set())
            other = {c: code for c, code in said.other_form(plan, prof, t.rows).items() if c not in settled}
            if not other:
                break
            prof.update({c: profile_column(c, [r.get(c) for r in t.rows], code) for c, code in other.items()})
            settled.update(other)
        said.planned(plan, prof)
        plan.said = said.about({plan.concept, *plan.link_concepts(), *said.names_of(t.name)})
        concepts.add(plan.concept)
        concepts.update(plan.link_concepts())
        plans.append(plan)
    return plans


TRIES = 3  # times that a file is planned again because of what somebody changed meanwhile


class _SaidAnew(Exception):
    """Somebody wrote down something else about these types, or limited who sees them, while the file was being loaded."""


def said_anew(conn: Connection, ws: str, plans: list[TablePlan]) -> bool:
    """Asked once the types are held, so that no kind and no limit can change between this and the end of the load."""
    from .modelling import Said
    now = Said(conn, ws)
    return any(now.about(set(p.said)) != p.said or now.shows(p) for p in plans)


def write_extraction(conn: Connection, ws: str, job_id: str, file_row: Any, extraction: Extraction,
                     profiles: list[dict[str, dict]], plans: list[TablePlan]) -> GraphWriter:
    """Put what was read from a file into the graph. The load job keeps the result, and a preview takes it back."""
    from .combine import settle
    from .modelling import misfits
    fid = file_row.id
    # Reprocessing replaces this file's own evidence; identities are deterministic. An older version
    # of the same file steps back first, so that only what the new one still says stays in the graph.
    withdrawn = withdraw_file(conn, ws, fid)
    alike, f = None, T.files.c
    # One load of a name at a time, so that two workers cannot each miss the other's.
    conn.execute(sa.select(f.id).where(f.workspace_id == ws, f.filename == file_row.filename).order_by(f.id).with_for_update()).all()
    if came_too_late(conn, ws, file_row):
        raise ExtractionError("NEWER_VERSION", "A newer version of this file is in use. To go back to this one, upload it again")
    before = replaces(conn, ws, file_row)
    for old in before:
        if conn.execute(T.files.update().where(f.id == old, f.status != "SUPERSEDED").values(status="SUPERSEDED")).rowcount \
                and old == before[-1] and len(extraction.tables) == 1 and not extraction.blocks:
            alike = old
        else:
            withdrawn |= withdraw_file(conn, ws, old)
    if before and before[-1] != file_row.supersedes:
        conn.execute(T.files.update().where(f.id == fid).values(supersedes=before[-1]))
    knowledge.file_forgotten(conn, fid)
    link_history.file_forgotten(conn, ws, fid)
    conn.execute(T.value_periods.delete().where(T.value_periods.c.file_id == fid))
    day_sheets.forget(conn, fid)
    conn.execute(T.assertions.delete().where(T.assertions.c.file_id == fid))
    conn.execute(T.doc_blocks.delete().where(T.doc_blocks.c.file_id == fid))
    conn.execute(T.records.delete().where(T.records.c.file_id == fid))
    old_ds = conn.execute(sa.select(T.datasets).where(T.datasets.c.file_id == fid)).mappings().all()
    m = T.mappings.c
    labels.moved(conn, ws, fid, [(tid, prop) for tid, prop in conn.execute(sa.select(m.object_type_id, m.property_name).where(
        m.dataset_id.in_([d["id"] for d in old_ds]), m.object_type_id.is_not(None), m.property_name.is_not(None)))])
    old_by_part = {d["source_part"] or d["name"]: d for d in old_ds}
    settle(conn, ws, fid, plans)
    w = GraphWriter(conn, ws, job_id, fid, file_row.filename, quick=not any(p.period for p in plans) and not any(t.as_on for t in extraction.tables) and not V.in_use(conn, ws),
                    settles=len(extraction.tables) == 1 and not extraction.blocks)
    dataset_ids = []
    for t, prof, plan in zip(extraction.tables, profiles, plans):
        cols = list(prof.values())
        quality = quality_findings(cols, plan.key_column, len(t.rows), history=plan.period is not None)
        if t.notes:
            quality += [{"severity": "info", "column": None, "code": "EXTRACTION_NOTE", "message": n}
                        for n in t.notes]
        if not plan.key_column:
            quality += _read_with_a_key(conn, ws, t.name, prof, fid) + _known_by_content(conn, ws, fid, plan.concept)
        quality += misfits(plan, t.rows, lambda v, c, kind, p=prof: normalize_value(v, kind, p[c].get("day_month") == "month", p[c].get("mark")))
        prev = old_by_part.get(t.part or t.name)
        ds_name = t.name if not file_row.dataset_name else (
            file_row.dataset_name if len(extraction.tables) == 1 else f"{file_row.dataset_name} / {t.part or t.name}")
        column_meta = [{"name": c, "type": prof[c]["type"]} for c in t.columns]
        if prev:
            ds_id = prev["id"]
            version = prev["schema_version"] + (1 if prev["columns"] != column_meta else 0)
            conn.execute(T.datasets.update().where(T.datasets.c.id == ds_id).values(
                name=ds_name, row_count=len(t.rows), columns=column_meta, profile=jsonable(prof),
                quality=jsonable(quality), schema_version=version, updated_at=T.now()))
            conn.execute(T.mappings.delete().where(T.mappings.c.dataset_id == ds_id))
        else:
            ds_id = T.new_id("ds")
            version = 1
            conn.execute(T.datasets.insert().values(
                id=ds_id, workspace_id=ws, name=ds_name, kind="table", file_id=fid, source_part=t.part or t.name,
                row_count=len(t.rows), columns=column_meta, profile=jsonable(prof),
                quality=jsonable(quality), schema_version=1, created_at=T.now(), updated_at=T.now()))
        if not prev or version != prev["schema_version"]:
            conn.execute(T.schema_versions.insert().values(
                id=T.new_id("sv"), workspace_id=ws, dataset_id=ds_id, version=version, columns=column_meta,
                file_id=fid, created_at=T.now()))
        dataset_ids.append(ds_id)
        if not t.rows and (day := day_sheets.starts(t)):  # nobody is in it, which ends the list before it and says nothing about any type
            withdrawn |= withdraw_file(conn, ws, alike) if alike else set()
            day_sheets.note(conn, ws, ds_id, fid, t, day)
            continue
        withdrawn |= ingest_table(w, t, prof, plan, ds_id, alike)
    tell_again(conn, ws)
    doc_oid = None
    if extraction.blocks or file_row.format in ("pdf", "docx", "txt", "md"):
        doc_oid = ingest_document(w, extraction, file_row)
        if not extraction.tables:
            prev = old_by_part.get("document")
            if prev is None:
                conn.execute(T.datasets.insert().values(
                    id=T.new_id("ds"), workspace_id=ws, name=file_row.filename, kind="document", file_id=fid,
                    source_part="document", object_type_id=type_id_for(ws, DOCUMENT_CONCEPT),
                    row_count=len(extraction.blocks), columns=[], profile={}, quality=[],
                    schema_version=1, created_at=T.now(), updated_at=T.now()))
    over = day_sheets.settle(conn, ws)
    withdrawn |= day_sheets.only_rows(conn, over)
    w.touched |= withdrawn | over
    # New identities may be mentioned in documents uploaded earlier.
    if w.created and not doc_oid:
        keys, titles = mention_index(conn, ws, only_ids=w.created)
        if keys or titles:
            blocks = conn.execute(sa.select(T.doc_blocks.c.object_id, T.doc_blocks.c.file_id,
                                            T.doc_blocks.c.location, T.doc_blocks.c.text)
                                  .where(T.doc_blocks.c.workspace_id == ws).limit(20000)).all()
            n = link_mentions(conn, ws, [(b.object_id, b.file_id, b.location, b.text) for b in blocks],
                              keys, titles, job_id)
            w.stats["mentions_linked"] += n
            w.stats["links_created"] += n
    merged = set(conn.execute(sa.select(T.objects.c.id).where(
        T.objects.c.workspace_id == ws, T.objects.c.merged_into.is_not(None))).scalars())
    w.touched = {_resolve_owner_object(conn, ws, o) if o in merged else o for o in w.touched}
    if w.rules is not None:
        w.follow(Rules.load(conn, ws))
        w.compare()
    rstats = recompute_objects(conn, ws, w.touched - w.settled - (w.same - withdrawn), job_id, f"ingested {file_row.filename}", withdrawn)
    w.stats["objects_updated"] = max(rstats["objects_updated"] + len(w.settled) - w.stats["objects_created"] - w.stats["stubs_created"], 0)
    w.stats["conflicts"] = rstats["conflicts"]
    w.stats["objects_retired"] = rstats["objects_retired"]
    w.stats["links_created"] += value_links.tie(conn, ws, job_id, w.touched)
    w.stats["objects_touched"] = len(w.touched)
    return w


def process_job(engine: Engine, store: ObjectStore, job_id: str, max_file_bytes: int, max_rows: int) -> str:
    from .combine import changed, was_made
    with engine.connect() as conn:
        job = conn.execute(sa.select(T.jobs).where(T.jobs.c.id == job_id)).first()
        file_row = conn.execute(sa.select(T.files).where(T.files.c.id == job.file_id)).first()
        made = was_made(conn, file_row.id)
    ws, fid = job.workspace_id, file_row.id
    with engine.begin() as conn:
        conn.execute(T.jobs.update().where(T.jobs.c.id == job_id).values(
            started_at=T.now(), attempts=job.attempts + 1, error=None))
    try:
        emit(engine, ws, job_id, fid, "EXTRACTING", f"Extracting {file_row.filename}",
             {"attempt": job.attempts + 1, "format": file_row.format})
        data = store.read(file_row.storage_key, max_file_bytes)
        if hashlib.sha256(data).hexdigest() != file_row.sha256:
            raise ExtractionError("CHECKSUM_MISMATCH", "Stored object no longer matches its recorded checksum")
        fmt = file_row.format or detect_format(file_row.filename) or ""
        extraction = extract(fmt, data, file_row.filename, max_rows, as_is=made)
        emit(engine, ws, job_id, fid, "EXTRACTING", "Extraction finished",
             {"tables": [{"name": t.name, "rows": len(t.rows), "columns": len(t.columns)} for t in extraction.tables],
              "text_blocks": len(extraction.blocks), "warnings": extraction.warnings, "metadata": extraction.metadata})
        _check_cancel(engine, job_id)
        held, broken = _checked(engine, job, file_row, extraction)
        if held:
            return "HELD"

        emit(engine, ws, job_id, fid, "PROFILING", "Profiling columns and data quality")
        profiles = [_profiles(t) for t in extraction.tables]
        _check_cancel(engine, job_id)

        emit(engine, ws, job_id, fid, "SCHEMA_DISCOVERY", "Discovering keys, types and relationships")
        with engine.connect() as conn:
            plans = plan_tables(conn, ws, extraction, profiles, fid)
        emit(engine, ws, job_id, fid, "SCHEMA_DISCOVERY", "Ontology proposal ready", {"proposals": [
            {"table": t.name, "object_type": p.type_name, "key": p.key_column, "title": p.title_column,
             "links": [pascal(c) for c in p.link_concepts()], "rationale": p.rationale}
            for t, p in zip(extraction.tables, plans)]})
        _check_cancel(engine, job_id)
        emit(engine, ws, job_id, fid, "MAPPING", "Mapping columns to object properties",
             {"mappings": sum(len(p.mappings) for p in plans)})

        emit(engine, ws, job_id, fid, "ENTITY_RESOLUTION", "Resolving identities against the existing graph")
        _check_cancel(engine, job_id)
        emit(engine, ws, job_id, fid, "GRAPH_UPDATING", "Writing objects, links and evidence")
        for again in range(TRIES, -1, -1):
            try:
                with engine.begin() as conn:
                    w = write_extraction(conn, ws, job_id, file_row, extraction, profiles, plans)
                    if said_anew(conn, ws, plans):
                        raise _SaidAnew("What is written down about these types kept changing while the file was loaded")
                fid = w.file_id  # it can have taken over the id of the version before it
                break
            except _SaidAnew:  # nothing of it was kept
                if not again:
                    raise  # the worker tries later
                with engine.connect() as conn:
                    plans = plan_tables(conn, ws, extraction, profiles, fid)
        if sum(len(t.rows) for t in extraction.tables) - (w.stats["rows_unchanged"] if w.stayed else 0) >= bulk.ENOUGH:
            bulk.counted(engine, (T.objects, T.links, T.records, T.assertions, T.object_versions, T.value_periods))
        _check_cancel(engine, job_id)

        emit(engine, ws, job_id, fid, "VALIDATING", "Validating graph integrity and flagging duplicates")
        with engine.begin() as conn:
            w.stats["duplicates_flagged"], w.stats["duplicates_later"] = suggest_duplicates(conn, ws, w.touched)
            if extraction.needs_review:
                _open_task(conn, ws, "extraction", f"extraction:{fid}", f"{file_row.filename}: needs review",
                           {"file_id": fid, "reason": extraction.needs_review})
            orphan_links = conn.execute(sa.select(sa.func.count()).select_from(T.links).where(
                T.links.c.workspace_id == ws, T.links.c.source_id == T.links.c.target_id)).scalar()
        stats = {**dict(w.stats), "warnings": extraction.warnings, "self_links": orphan_links,
                 "tables": len(extraction.tables)}
        final = "NEEDS_REVIEW" if extraction.needs_review else (
            "PARTIALLY_COMPLETED" if extraction.warnings and w.stats.get("rows_without_key") else "COMPLETED")
        with engine.begin() as conn:
            conn.execute(T.jobs.update().where(T.jobs.c.id == job_id).values(
                state=final, stats=jsonable(stats), finished_at=T.now(), lease_owner=None, lease_expires_at=None))
            conn.execute(T.files.update().where(T.files.c.id == fid).values(
                extraction_version=EXTRACTION_VERSION, summary=jsonable(stats), error=extraction.needs_review))
            changed(conn, ws, file_row.filename)  # with the job, so that a stop right after it loses no run
        emit(engine, ws, job_id, fid, final, ". ".join(filter(None, [_summary(file_row.filename, stats), broken])), stats)
        return final
    except Cancelled:
        _finish_failed(engine, ws, job_id, fid, "CANCELLED", "Cancelled by user", retry=False)
        return "CANCELLED"
    except ExtractionError as exc:
        _finish_failed(engine, ws, job_id, fid, "FAILED", f"{exc.code}: {exc.message}", retry=False)
        return "FAILED"
    except FileNotFoundError:
        _finish_failed(engine, ws, job_id, fid, "FAILED", "STORAGE_MISSING: the uploaded object was not found",
                       retry=False)
        return "FAILED"


def _checked(engine: Engine, job: Any, file_row: Any, extraction: Extraction) -> tuple[str, str]:
    """Why this file is held, if a check stops it, and what else the checks found."""
    from . import file_checks as FC
    from . import notices as NT
    ws, fid = job.workspace_id, file_row.id
    with engine.begin() as conn:
        judged = FC.judge(conn, ws, file_row.filename, extraction)
        if not judged:
            return "", ""
        FC.remember(conn, judged)
        stops, warns = FC.told(judged, "stop"), FC.told(judged, "warn")
        loaded = conn.execute(sa.select(T.datasets.c.id).where(T.datasets.c.file_id == fid).limit(1)).first() is not None
        if stops and not loaded and job.kind != FC.ANYWAY:
            f = T.files.c
            earlier = conn.execute(sa.select(f.id).where(f.id.in_(replaces(conn, ws, file_row)), in_graph(f))).first()
            held = f"Held: {stops}. " + ("The earlier version is still in use" if earlier else "Nothing was loaded")
            conn.execute(T.jobs.update().where(T.jobs.c.id == job.id).values(
                state="HELD", finished_at=T.now(), lease_owner=None, lease_expires_at=None))
            conn.execute(T.files.update().where(f.id == fid).values(status="HELD", error=held, updated_at=T.now()))
            # With the rest: once this is known the file can be queued again, and nothing may set it back to held.
            conn.execute(T.job_events.insert().values(workspace_id=ws, job_id=job.id, file_id=fid, state="HELD", message=held[:500],
                                                      detail={}, created_at=T.now()))
            NT.file_checked(conn, ws, file_row, held, held=True)
            return held, ""
        said = ". ".join(filter(None, [f"A check that stops was broken: {stops}" if stops else "", f"A check found something: {warns}" if warns else ""]))
        if said:
            NT.file_checked(conn, ws, file_row, said, held=False)
    return "", said


def _summary(name: str, s: dict) -> str:
    parts = [f"{s.get('rows', 0)} rows"] if s.get("rows") else []
    parts.append(f"{s.get('objects_created', 0)} new objects")
    if s.get("stubs_enriched"):
        parts.append(f"{s['stubs_enriched']} referenced objects enriched")
    if s.get("objects_updated"):
        parts.append(f"{s['objects_updated']} existing objects updated")
    if s.get("objects_retired"):
        parts.append(f"{s['objects_retired']} objects no longer in any source")
    parts.append(f"{s.get('links_created', 0)} new links")
    if s.get("conflicts"):
        parts.append(f"{s['conflicts']} conflicts")
    if s.get("duplicates_flagged"):
        parts.append(f"{s['duplicates_flagged']} possible duplicates for review")
    if s.get("duplicates_later"):
        parts.append("duplicates are looked for in the background")
    return f"{name}: " + ", ".join(parts)


def _finish_failed(engine: Engine, ws: str, job_id: str, fid: str, state: str, message: str, retry: bool) -> None:
    with engine.begin() as conn:
        conn.execute(T.jobs.update().where(T.jobs.c.id == job_id).values(
            state=state, error=message, finished_at=T.now(), lease_owner=None, lease_expires_at=None))
        conn.execute(T.files.update().where(T.files.c.id == fid).values(error=message))
    emit(engine, ws, job_id, fid, state, message, {"error": message})
