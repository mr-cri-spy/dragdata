"""What depends on this: the question to ask before deleting a file or changing the ontology.

Two answers, both exact and without a model:

* ``usage`` reads the definitions. For one object type it lists the columns that feed each property,
  and every interface, metric, rule, action and automatic request that reads or sets it.
* ``without_file`` deletes the file for real inside a transaction, measures the result and rolls it back.
  ``with_file`` does the same with a file that is not uploaded yet. Both run the same code as the delete
  and the load themselves, so a preview cannot follow other rules than what would happen.
"""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from . import actions as AX
from . import by_function as BF
from . import conditions
from . import dashboards as DB
from . import db as T
from . import explorations as X
from . import file_checks as FC
from . import formulas as F
from . import graphops as G
from . import interfaces as I
from . import measures as M
from . import saved_sql as SQ
from . import shared_properties as SP
from .combine import read_by
from .extract import detect_format, extract
from .pipeline import _profiles, earlier_file, plan_tables, remove_file, write_extraction
from .row_limits import of_members
from .visibility import EVERYTHING, View

MAX_VALUES = 60_000  # values of one file that a preview will take out and put back, a few seconds
MAX_COLUMNS = 500  # in all tables of a previewed file
MAX_BYTES = 5 * 1024 * 1024  # of a file that is previewed before it is uploaded
MAX_MEASURES = 25


class Busy(RuntimeError):
    """Something else is changing the same objects."""


# --------------------------------------------------------------------------- definitions
def usage(conn: Connection, ws: str, type_id: str, role: str = "viewer", view: View | None = None) -> dict | None:
    """What feeds each property of one type, and what uses it. ``property`` is null where the whole type is used.

    Automatic requests and limited members are listed for an owner only, as everywhere else.
    An editor or owner also gets the saved explorations and queries that ``view`` lets them open."""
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
    may = {x["id"] for x in [*X.listed(conn, ws, view), *SQ.listed(conn, ws, view)]} if view is not None and role != "viewer" else set()
    found = [{**u, "reads": _joined(u["reads"])} for u in _uses(conn, ws, type_id)
             if u["reads"] and (role == "owner" or u["kind"] not in ("automation", "member")) and (u["kind"] not in ("exploration", "query") or u["name"] in may)
             and not (view is not None and (u["kind"] == "dashboard" and u["name"] in view.boards or u["kind"] in ("metric", "rule") and u["name"] in view.measures
                                           or u["kind"] == "action" and u["name"] in view.actions
                                           or u["kind"] == "automation" and (u["of"][0] in view.measures or u["of"][1] in view.actions)))]
    for x in found:
        x.pop("of", None)
    return {"type": {"id": t["id"], "name": t["name"]}, "properties": list(dict.fromkeys([p["name"] for p in t["properties"]] + [x["name"] for x in F.listed(conn, ws).get(type_id, [])])),
            "fed_by": [{k: r[k] for k in ("property", "column", "table", "file_id", "filename")} for r in fed], "used_by": found}


def _joined(reads: list[dict]) -> list[dict]:
    """One entry for each property, however many ways it is used."""
    out: dict[str | None, list[str]] = {}
    for r in reads:
        if r["how"] not in out.setdefault(r["property"], []):
            out[r["property"]].append(r["how"])
    return [{"property": p, "how": ", ".join(h)} for p, h in out.items()]


def _uses(conn: Connection, ws: str, type_id: str, every: dict[str, list[dict]] | None = None,
          queries: list[dict] | None = None) -> Iterator[dict]:
    """``every`` is what ``formulas.listed`` gives and ``queries`` what ``saved_sql.uses`` gives, for a caller that asks about many types."""
    names: dict[str, dict[str, str] | None] = {type_id: None}  # what a definition may be about -> its names for our properties
    shapes = I.list_interfaces(conn, ws)
    for i in shapes:
        for x in i["implementations"]:
            if x["object_type_id"] == type_id:
                names[i["id"]] = x["properties"]
                yield {"kind": "interface", "name": i["name"], "title": i["name"],
                       "reads": [{"property": own, "how": f"as {shared}"} for shared, own in x["properties"].items()]}

    named = G._type_map(conn, ws)
    for s in SP.listed(conn, ws):
        if type_id in s["used_by"]:
            others = " and ".join(named[t]["name"] for t in s["used_by"] if t != type_id and t in named)
            yield {"kind": "shared property", "name": s["name"], "title": s["name"],
                   "reads": [{"property": s["name"], "how": f"shared with {others}" if others else "shared"}]}

    queries = SQ.uses(conn, ws) if queries is None else queries
    every = F.listed(conn, ws) if every is None else every
    formulas = every.get(type_id, [])
    behind = {f["name"]: f["reads"] for f in formulas}
    for f in formulas:
        yield {"kind": "formula", "name": f["name"], "title": f["name"], "reads": [{"property": p, "how": "works with it"} for p in f["reads"]]}

    far: dict[tuple[str, str], list[str | None]] = {}  # formulas of other types that read ours over a link -> our properties
    types = named
    for tid, theirs in every.items():
        for f in theirs:
            for x in f["linked"]:
                if x["type_id"] == type_id:
                    title = f"{types[tid]['name']}.{f['name']}"
                    far[tid, f["name"]] = x["properties"] or [None]
                    yield {"kind": "formula", "name": title, "title": title,
                           "reads": [{"property": p, "how": "reads it on linked records" if p else "counts linked records"} for p in far[tid, f["name"]]]}

    def reads(about: str, pairs: list[tuple[str | None, str]]) -> list[dict]:
        if about not in names:
            return [{"property": b, "how": f"over a link, by the formula {types[about]['name']}.{p}"} for p, _ in pairs for b in far.get((about, p or ""), ())]
        own = names[about]
        if own is None:
            pairs = [*pairs, *((b, f"through the formula {p}") for p, _ in pairs for b in behind.get(p or "", ()))]
        return [{"property": p if p is None or own is None else own.get(p), "how": how} for p, how in pairs]

    links = {k: lt for k, lt in G._link_type_map(conn, ws).items() if type_id in (lt["source_type_id"], lt["target_type_id"])}
    x = T.measures.c
    rows = conn.execute(sa.select(x.id, x.name, x.definition).where(x.workspace_id == ws).order_by(x.kind.desc(), x.title)).all()
    by_measure: dict[str, list[dict]] = {}
    titles: dict[str, str] = {}
    named_as: dict[str, str] = {}
    saved = {r.name: M.MeasureDefinition.model_validate(r.definition) for r in rows}

    def _asked(ids: set[str | None]) -> list[dict]:
        """What the saved queries with these ids read of this type."""
        asked = [x for kept in queries if kept["id"] in ids for x in kept["reads"]]
        return [r for about, p in asked if about not in links
                for r in reads(about, [(p, "reads it with a saved query" if p else "reads these objects with a saved query")])] + [
            {"property": None, "how": f"joins over {links[about]['name']} with a saved query"} for about, _ in asked if about in links]

    def _by_code(functions: set[str]) -> list[dict]:
        return [{"property": p, "how": "a function in code works with it" if p else "a function in code reads these objects"}
                for p in BF.about(conn, ws, functions, type_id)]

    def of(d: M.MeasureDefinition) -> list[dict]:
        pairs: list[tuple[str | None, str]] = []
        if d.property:
            pairs.append((d.property, {"sum": "adds it up", "avg": "averages it", "count_distinct": "counts its different values",
                                       "min": "finds the smallest", "max": "finds the largest", "percentile": "finds the value at one place in it"}[d.aggregate]))
        if d.times:
            pairs.append((d.times, "multiplies by it"))
        if d.group_by:
            pairs.append((d.group_by, "groups by it"))
        if d.then_by:
            pairs.append((d.then_by, "groups by it"))
        pairs += [(c.property, "a condition") for c in d.conditions if c.property]
        got = reads(d.object_type_id, pairs or [(None, "counts these objects")])
        got += _asked({c.query for c in d.conditions if c.query})
        if type_id in types:
            got += _by_code({c.function for c in d.conditions if c.function})
        if d.object_type_id not in names and _counts(shapes, d) & links.keys():
            got += [{"property": None, "how": "a condition on links"}]
        return got

    for r in rows:
        d = saved[r.name]
        got = of(d)
        for part in M.parts_of(d, saved):
            got += [{"property": g["property"], "how": f"through {part.title}"} for g in of(part)]
        by_measure[r.id], titles[r.id], named_as[r.id] = got, d.title, d.name
        yield {"kind": d.kind, "name": d.name, "title": d.title, "reads": got}

    for board in DB.uses(conn, ws):
        got = [r for about, p in board["reads"] for r in reads(about, [(p, "shows it" if p else "shows these objects")])]
        if type_id in types:
            got += _by_code(board["functions"])
        yield {"kind": "dashboard", "name": board["id"], "title": board["name"], "reads": got}

    for kept in X.uses(conn, ws):
        got = [r for about, p, how in kept["reads"] for r in reads(about, [(p, how)])]
        if any(s.object_type_id not in names and _counts(shapes, s) & links.keys() for s in kept["steps"]):
            got.append({"property": None, "how": "a condition on links"})
        yield {"kind": "exploration", "name": kept["id"], "title": kept["name"], "reads": got}

    for kept in queries:
        got = [r for about, p in kept["reads"] if about not in links for r in reads(about, [(p, "reads it" if p else "reads these objects")])]
        got += [{"property": None, "how": f"joins over {links[about]['name']}"} for about, _ in kept["reads"] if about in links]
        yield {"kind": "query", "name": kept["id"], "title": kept["name"], "reads": got}

    a = T.action_types.c
    by_action: dict[str, list[dict]] = {}
    for act in conn.execute(sa.select(a.id, a.name, a.title, a.definition).where(
            a.workspace_id == ws, a.status == "active").order_by(a.title)):
        ad = act.definition
        pairs = [(e["property"], "changes it") for e in ad["edits"] if e["op"] == "set_property"]
        pairs += [(None, "deletes one") for e in ad["edits"] if e["op"] == "delete_object"]
        pairs += conditions.reads(ad)
        pairs += [(n["property"], "tells the person it names") for n in ad.get("notify", ()) if n.get("property")]
        pairs += [(i["property"], "works something out with it" if k.get("formula") else "looks something up with it") for k in ad.get("lookups", ()) for i in k["inputs"] if i.get("property")]
        pairs += [(i["property"], "works out with it what linked records get") for e in ad["edits"] for i in (e.get("each") or {}).get("inputs", ()) if i.get("property")]
        pairs += [(i["property"], "a function decides with it what changes") for e in ad["edits"] if e["op"] == "by_function" for i in e["inputs"] if i.get("property")]
        got = reads(ad["object_type_id"], pairs or [(None, "applies to these objects")])
        got += _asked({k.get("query") for k in ad.get("lookups", ())})
        in_code = {k["function"] for k in ad.get("lookups", ()) if k.get("function")} | {e["function"] for e in ad["edits"] if e["op"] == "by_function"}
        if type_id in types:
            got += _by_code(in_code)
        inputs = {p["name"]: p.get("object_type_id") for p in ad["parameters"]}
        got += [r for k in ad.get("lookups", ()) if k.get("chosen") for r in reads(inputs[k["chosen"]], [(k["property"], "reads it from a chosen record")])]
        got += [r for about, p in conditions.reads_chosen(ad) for r in reads(about, [(p, "limits what can be chosen")])]
        if any(p.get("object_type_id") in names for p in ad["parameters"]):
            got.append({"property": None, "how": "asks for one as an input"})
        edits = ad["edits"]
        if ad["object_type_id"].startswith("if_") and any(e["op"] in ("set_linked", "remove_link", "create_object") for e in edits):
            edits = _on_each_type(conn, ws, ad)
        for e in edits:
            if e["op"] == "set_linked" and e["object_type_id"] == type_id:
                got.append({"property": e["property"], "how": "changes it on linked records"})
                of_them = {p for p in ((e.get("each") or {}).get("sort_by"), *(i.get("linked") for i in (e.get("each") or {}).get("inputs", ()))) if p}
                got += [{"property": p, "how": "works out what each linked record gets"} for p in sorted(of_them)]
                if e.get("only_if"):
                    got.append({"property": e["only_if"]["property"], "how": "a condition"})
            if e["op"] == "remove_link" and e["object_type_id"] == type_id:
                got.append({"property": None, "how": "removes links to it"})
            if (e.get("then") or {}).get("from_type_id") == type_id:
                got.append({"property": None, "how": "goes through its links to reach other records"})
            if e["op"] == "create_object" and e["object_type_id"] == type_id:
                got += [{"property": None, "how": "creates one, or changes it if it is there" if e.get("if_exists") else "creates one"},
                        *({"property": v["property"], "how": "fills it in on a new one, or changes it" if e.get("if_exists") else "fills it in on a new one"} for v in e["values"])]
        by_action[act.id], titles[act.id] = got, act.title
        yield {"kind": "action", "name": act.name, "title": act.title, "reads": got}

    sees = of_members(conn, ws)
    for uid, email in conn.execute(sa.select(T.users.c.id, T.users.c.email).where(T.users.c.id.in_(list(sees))).order_by(T.users.c.email)):
        got = [{"property": s["property"], "how": "decides what they see"} for s in sees[uid] if s["object_type_id"] == type_id]
        yield {"kind": "member", "name": uid, "title": email, "reads": got}

    u = T.automations.c
    for auto in conn.execute(sa.select(u.id, u.measure_id, u.action_type_id).where(u.workspace_id == ws).order_by(u.id)):
        both = {g["property"]: g for g in [*by_measure.get(auto.measure_id, []), *by_action.get(auto.action_type_id, [])]}
        if both and auto.measure_id in titles and auto.action_type_id in titles:
            yield {"kind": "automation", "name": auto.id, "of": (named_as[auto.measure_id], auto.action_type_id), "title": f"{titles[auto.measure_id]}, then {titles[auto.action_type_id]}",
                   "reads": [{"property": p, "how": "through its rule or action"} for p in both]}


def _on_each_type(conn: Connection, ws: str, definition: dict) -> list[dict]:
    """The edits of an action on an interface, as each type it works on would make them."""
    try:
        _, own, _ = AX.per_type(conn, ws, AX.ActionDefinition.model_validate(definition))
    except AX.ActionError:  # the interface needs fixing first
        return []
    return [e for d in own.values() for e in d.model_dump(mode="json")["edits"]]


def _counts(shapes: list[dict], d: M.MeasureDefinition | X.E.Step) -> set[str]:
    """The link types that the conditions of ``d`` count. An interface can stand for several with one name."""
    named = {c.link_type_id for c in d.conditions if c.link_type_id}
    shape = next((i for i in shapes if i["id"] == d.object_type_id), None)
    return named if shape is None else {own["link_type_id"] for x in shape["implementations"]
                                        for name, own in x["links"].items() if name in named}


# --------------------------------------------------------------------------- a file that is not there
@contextmanager
def taken_back(engine: Engine) -> Iterator[Connection]:
    """A transaction that is always rolled back, and that gives up rather than hold up a real change.

    It sees one state of the data from start to end, so what others change meanwhile is not taken for its own effect."""
    how = {"isolation_level": "REPEATABLE READ"} if engine.dialect.name == "postgresql" else {}
    with engine.connect().execution_options(**how) as conn, conn.begin() as tx:
        try:
            if conn.dialect.name == "postgresql":  # give up before a real load has to wait for a preview
                conn.execute(sa.text("SET LOCAL lock_timeout = '1s'"))
            yield conn
        except sa.exc.OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) in ("55P03", "40P01", "40001") or "locked" in str(exc.orig):
                raise Busy("DataGram is changing the same objects right now. Try again in a moment") from exc
            raise
        finally:
            tx.rollback()


def without_file(engine: Engine, ws: str, file_id: str, view: View = EVERYTHING) -> dict:
    """What deleting the file would change: objects, links, and the value of each metric and rule before and after."""
    with taken_back(engine) as conn:
        name = conn.execute(sa.select(T.files.c.filename).where(T.files.c.id == file_id)).scalar_one()
        return {"combined": read_by(conn, ws, name), **_without(conn, ws, file_id, view)}


def _without(conn: Connection, ws: str, file_id: str, view: View) -> dict:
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
    names = [n for n in _touched_measures(conn, ws, touched_types) if n not in view.measures]
    old = {n: _value(conn, ws, n, view) for n in names[:MAX_MEASURES]}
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
        # Judged by what the reader sees, or the count would tell that a hidden value is among those of this file.
        what = "removed" if now != "active" else "changed" if view.props(tid, left) != view.props(tid, props) else "unchanged"
        counts[tid][what] += 1
    new = {n: _value(conn, ws, n, view) for n in old}
    return {"measured": True, "note": None, "links_removed": max(0, had - links()),
            "objects": [{"type": types[tid]["name"] if tid in types else "Unknown", "removed": c["removed"], "changed": c["changed"],
                         "unchanged": c["unchanged"]} for tid, c in sorted(counts.items(), key=lambda x: -x[1]["removed"])],
            "measures": [_moved(old[n], new[n]) for n in old],
            "measures_not_checked": max(0, len(names) - MAX_MEASURES)}


def _moved(old: dict, new: dict) -> dict:
    """One metric or rule before and after."""
    was, now = old["groups"], new["groups"]
    differ = Counter(g[0] for g in was.keys() | now.keys() if was.get(g) != now.get(g))
    changed = differ["cell"] or differ["groups"] or differ["columns"]  # a changed cell says it already for its row and column
    return {**{k: v for k, v in old.items() if k != "groups"}, "after": new["before"], "problem": new["problem"],
            "groups_changed": changed, "moved": old["before"] != new["before"] or changed > 0}


# --------------------------------------------------------------------------- a file that is not there yet
def with_file(engine: Engine, ws: str, name: str, data: bytes, user_id: str, max_rows: int) -> dict:
    """What uploading this file would change. It is loaded for real, measured, and taken back."""
    digest = hashlib.sha256(data).hexdigest()
    fmt = detect_format(name) or ""
    out: dict = {"measured": False, "note": None, "filename": name, "replaces": None, "tables": [], "warnings": [], "combined": []}
    with engine.connect() as conn:
        same, replaced = earlier_file(conn, ws, name, digest)
    if same:
        return {**out, "note": f"{same.filename} already holds exactly this content, so uploading it changes nothing"}
    with engine.connect() as conn:
        out["combined"] = read_by(conn, ws, replaced.filename if replaced else name)
    extraction = extract(fmt, data, name, max_rows)
    out |= {"replaces": {"filename": replaced.filename, "created_at": replaced.created_at} if replaced else None,
            "warnings": [*extraction.warnings, *([extraction.needs_review] if extraction.needs_review else [])]}
    with engine.connect() as conn:
        judged = FC.judge(conn, ws, name, extraction)
    if stops := FC.told(judged, "stop"):
        out["held"] = stops
    if warns := FC.told(judged, "warn"):
        out["warnings"].append(f"A check found something: {warns}")
    columns = sum(len(t.columns) for t in extraction.tables)
    if columns > MAX_COLUMNS:  # each one is profiled, even in a file with no rows
        return {**out, "note": f"This file has {columns:,} columns, too many to try out here"}
    values = sum(len(t.rows) * len(t.columns) for t in extraction.tables)
    with engine.connect() as conn:
        # Loading it takes back what the earlier version says, which is as much work as deleting that version.
        taken = conn.execute(sa.select(sa.func.count()).select_from(T.assertions).where(
            T.assertions.c.workspace_id == ws, T.assertions.c.file_id == replaced.id)).scalar_one() if replaced else 0
        small = values + taken <= MAX_VALUES
        profiles = [_profiles(t) for t in extraction.tables] if small else []
        plans = plan_tables(conn, ws, extraction, profiles) if small else []
        before = {d.source_part or d.name: {c["name"] for c in d.columns} for d in conn.execute(sa.select(
            T.datasets).where(T.datasets.c.file_id == replaced.id, T.datasets.c.kind == "table"))} if replaced else {}
    for n, t in enumerate(extraction.tables):
        had = before.get(t.part or t.name)
        out["tables"].append({"name": t.name, "type": plans[n].type_name if small else None, "rows": len(t.rows),
                              "columns_added": [c for c in t.columns if had is not None and c not in had],
                              "columns_missing": sorted((had or set()) - set(t.columns))})
    gone = [p for p in before if p not in {t.part or t.name for t in extraction.tables}]
    if gone:
        out["warnings"].append(f"The earlier version also had the table {', '.join(sorted(gone))}")
    if not small:
        both = f" and the version it replaces holds {taken:,}" if taken else ""
        return {**out, "note": f"This file holds {values:,} values{both}, too many to try out here"}
    fid = T.new_id("fil")
    with taken_back(engine) as conn:
        now, tried = T.now(), conn.begin_nested()
        conn.execute(T.files.insert().values(
            id=fid, workspace_id=ws, filename=name, format=fmt, content_type="", size_bytes=len(data), declared_sha256=digest,
            sha256=digest, storage_key="", uploaded_by=user_id, supersedes=replaced.id if replaced else None, summary={},
            status="QUEUED", created_at=now, updated_at=now))
        row = conn.execute(sa.select(T.files).where(T.files.c.id == fid)).one()
        ids = write_extraction(conn, ws, "preview", row, extraction, profiles, plans).touched
        types = G._type_map(conn, ws)
        after, links_after = _objects(conn, ids), _links(conn, ws)
        names = _touched_measures(conn, ws, {tid for tid, *_ in after.values()})
        new = {n: _value(conn, ws, n) for n in names[:MAX_MEASURES]}
        tried.rollback()  # the same view of the data, without the file
        was, links_before = _objects(conn, ids), _links(conn, ws)
        old = {n: _value(conn, ws, n) for n in new}
    counts: dict[str, Counter] = defaultdict(Counter)
    for oid, (tid, active, props) in after.items():
        had_it = oid in was and was[oid][1]
        if active or had_it:
            counts[tid]["new" if not had_it else "removed" if not active else "unchanged" if was[oid][2] == props else "changed"] += 1
    return {**out, "measured": True, "links_added": len(links_after - links_before), "links_removed": len(links_before - links_after),
            "objects": [{"type": types[tid]["name"], **{k: c[k] for k in ("new", "changed", "removed", "unchanged")}}
                        for tid, c in sorted(counts.items(), key=lambda x: (-x[1].total(), types[x[0]]["name"]))],
            "measures": [_moved(old[n], new[n]) for n in new], "measures_not_checked": max(0, len(names) - MAX_MEASURES)}


def _objects(conn: Connection, ids: Iterable[str]) -> dict[str, tuple[str, bool, dict]]:
    """Type, whether it is in the graph, and properties of each object."""
    o, wanted, out = T.objects.c, sorted(ids), {}
    for i in range(0, len(wanted), 500):
        for r in conn.execute(sa.select(o.id, o.object_type_id, o.status, o.properties).where(o.id.in_(wanted[i:i + 500]))):
            out[r.id] = (r.object_type_id, r.status == "active", r.properties)
    return out


def _links(conn: Connection, ws: str) -> set[str]:
    lk = T.links.c
    return set(conn.execute(sa.select(lk.id).where(lk.workspace_id == ws, lk.status == "active")).scalars())


def _touched_measures(conn: Connection, ws: str, type_ids: set[str]) -> list[str]:
    """Metrics and rules that read one of these types, directly, through an interface, a link, a saved query or another metric, and all that a function lists objects for."""
    interfaces = I.list_interfaces(conn, ws)
    shapes = {i["id"]: {x["object_type_id"] for x in i["implementations"]} for i in interfaces}
    links = {k for k, lt in G._link_type_map(conn, ws).items() if type_ids & {lt["source_type_id"], lt["target_type_id"]}}
    m = T.measures.c
    rows = [M.MeasureDefinition.model_validate(d) for d in conn.execute(sa.select(m.definition).where(
        m.workspace_id == ws).order_by(m.kind, m.title)).scalars()]
    direct = {d.name for d in rows if shapes.get(d.object_type_id, {d.object_type_id}) & type_ids
              or _counts(interfaces, d) & links}
    reaching = F.reaching(conn, ws)
    direct |= {d.name for d in rows if any(reaching.get((d.object_type_id, p), set()) & type_ids for p in d.properties())}
    if any(c.query for d in rows for c in d.conditions):
        asked = {q["id"] for q in SQ.uses(conn, ws) if any(
            about in links or shapes.get(about, {about}) & type_ids or reaching.get((about, p), set()) & type_ids for about, p in q["reads"])}
        direct |= {d.name for d in rows if any(c.query in asked for c in d.conditions)}
    direct |= {d.name for d in rows if any(c.function for c in d.conditions)}  # its code does not tell every type that it follows links to
    saved = {d.name: d for d in rows}
    return [d.name for d in rows if d.name in direct or any(p.name in direct for p in M.parts_of(d, saved))]


def _value(conn: Connection, ws: str, name: str, view: View = EVERYTHING) -> dict:
    m = M.list_measures(conn, ws, view, name, every_group=True)[0]
    r = m["result"] or {}
    # Of a table also what each row and column comes to: an average of a row can move while each cell stays.
    groups = {(k, g["group"]): g["value"] for k in ("groups", "columns") for g in r.get(k) or []} | {
        ("cell", g, c): v for g, c, v in r.get("filled", [])}
    return {"name": name, "title": m["title"], "kind": m["kind"], "percent": m["percent"],
            "before": m["result"]["value"] if m["result"] else None, "problem": m["problem"],
            "groups": groups}
