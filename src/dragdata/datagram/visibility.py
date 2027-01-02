"""Who may see a property.

An owner can limit a property, such as a phone number or a salary, to editors or to owners, or put a security label on
it that only some people hold (``labels.py``), which can keep owners out as well. A
``View`` is what one reader may see, and everything that returns object data goes through it.
Agents, external AI and webhooks always get the viewer's view, whoever set them up.

Two layers, so a forgotten endpoint fails closed: ``guard`` refuses any workspace route that is not
in ``CLEARED`` to a reader with something hidden, and the cleared routes apply the ``View``.
"""
from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from fastapi import HTTPException, Request
from sqlalchemy.engine import Connection, Engine

from . import conditions as C
from . import db as T
from . import labels
from .auth import ROLES, membership, user_from_request
from .duplicates import words
from .row_limits import CLOSED, OPEN, Rows

if TYPE_CHECKING:
    from .interfaces import Target

HIDDEN = "Part of this is hidden from your role. Ask a workspace owner"


class View:
    """What one reader may see in one workspace. Falsy when nothing is hidden from them."""

    def __init__(self, hidden: dict[str, set[str]] | None = None, columns: dict[str, set[str]] | None = None,
                 shared: dict[str, dict[str, dict[str, str]]] | None = None, files: Iterable[str] = (), tables: Iterable[str] = (),
                 closed: Iterable[str] = (), boards: Iterable[str] = (), measures: Iterable[str] = (), actions: Iterable[str] = (), folders: Iterable[str] = ()):
        self.hidden = hidden or {}  # object type id -> property names
        self.columns = columns or {}  # dataset id -> source columns that feed them
        self.files, self.tables = frozenset(files), frozenset(tables)  # files that a label closes as a whole, and their datasets
        self.closed = frozenset(closed)  # types that a label closes with their names. ``Rows`` leaves out their records
        self.boards = frozenset(boards)  # dashboards in a folder that a label closes. Their values are hidden by the rest, so this alone hides no page
        self.measures = frozenset(measures)  # the names of the metrics and rules in such a folder, likewise
        self.actions = frozenset(actions)  # the names and the ids of the actions there, likewise
        self.folders = frozenset(folders)  # those folders, for what is asked for and not there yet
        self.shared = shared or {}  # interface id -> object type id -> shared name -> the type's own

    def __bool__(self) -> bool:
        return bool(self.hidden or self.files or self.closed)

    @classmethod
    def load(cls, conn: Connection, ws: str, role: str = "viewer", user_id: str | None = None) -> View:
        """Without ``user_id`` no security label is held."""
        v = T.property_visibility.c
        hidden: dict[str, set[str]] = defaultdict(set)
        for tid, prop, visible_to in conn.execute(sa.select(v.object_type_id, v.property, v.visible_to).where(
                v.workspace_id == ws)):
            if ROLES[visible_to] > ROLES[role]:
                hidden[tid].add(prop)
        for tid, prop in labels.unseen(conn, ws, user_id, role):
            hidden[tid].add(prop)
        closed = labels.closed_types(conn, ws, user_id, role)
        if hidden or closed:
            _follow(conn, ws, hidden, closed)
        files = labels.closed_files(conn, ws, user_id, role)
        tables = set(conn.execute(sa.select(T.datasets.c.id).where(T.datasets.c.file_id.in_(files))).scalars()) if files else set()
        columns: dict[str, set[str]] = defaultdict(set)
        if hidden:
            m = T.mappings.c
            for did, tid, prop, column in conn.execute(sa.select(
                    m.dataset_id, m.object_type_id, m.property_name, m.source_column).where(
                    m.workspace_id == ws, m.object_type_id.in_(list(hidden)))):
                if prop in hidden.get(tid, ()):
                    columns[did].add(column)
            d, made, seen = T.datasets.c, T.made_files.c, cls(hidden)
            for did, worked_out, conditions in conn.execute(sa.select(d.id, made.columns, made.conditions).join(
                    T.made_files, made.file_id == d.file_id).where(made.workspace_id == ws)):
                if gone := hidden_columns(worked_out, conditions, seen):
                    columns[did].update(gone)
        shared = {}
        if hidden or files:
            from .interfaces import list_interfaces  # it builds on this module
            shared = {i["id"]: {t["object_type_id"]: t["properties"] for t in i["implementations"]} for i in list_interfaces(conn, ws)}
        return cls(dict(hidden), dict(columns), shared, files, tables, closed, labels.closed_boards(conn, ws, user_id, role), labels.closed_measures(conn, ws, user_id, role),
                   labels.closed_actions(conn, ws, user_id, role), labels.closed_folders(conn, ws, user_id, role))

    def with_every_action(self) -> View:
        """For what an owner has set up to run by itself. Who hears of it is decided by what each of them may see."""
        return View(self.hidden, self.columns, self.shared, self.files, self.tables, self.closed, self.boards, self.measures)

    # ------------------------------------------------------------------ objects
    def hides(self, type_id: str | None, prop: str | None) -> bool:
        return prop in self.hidden.get(type_id or "", ())

    def hides_choice(self, ident: str, prop: str) -> bool:
        """Whether something that a record must have to be chosen is hidden, on an interface for any one of its types."""
        if not ident.startswith("if_"):
            return self.hides(ident, prop)
        if self and ident not in self.shared:
            return True  # the interface is gone, so it cannot be told
        return any(self.hides(tid, own.get(prop)) for tid, own in self.shared.get(ident, {}).items())

    def described(self, type_id: str | None, properties: list[dict]) -> list[dict]:
        """How properties are defined. A colour can name a value, so what is hidden comes without how it is shown."""
        return [{k: v for k, v in p.items() if k != "format"} if self.hides(type_id, p["name"]) else p for p in self.sourced(properties)]

    def sourced(self, properties: list[dict]) -> list[dict]:
        """Properties as they are kept. One that an action has added says which, so that is left out of it for a hidden action."""
        made = {f"action {a}" for a in self.actions}
        return [{**p, "sources": [s for s in p["sources"] if s not in made]} if made & {*(p.get("sources") or [])} else p for p in properties]

    def props(self, type_id: str, values: dict | None) -> dict:
        gone = self.hidden.get(type_id)
        return {k: v for k, v in (values or {}).items() if k not in gone} if gone else values or {}

    def conflicts(self, type_id: str, found: list | None) -> list:
        return [c for c in found or [] if not self.hides(type_id, c["property"])]

    def criteria(self, sees: list[dict] | None) -> list[dict] | None:
        """What a member or a group was limited to. A value to choose by that is hidden is left out, and that there is one is said."""
        return None if sees is None else [
            {**s, "values": [], "hidden": True} if s["property"] and self.hides_values(s["object_type_id"], s["property"]) else s for s in sees]

    def hides_values(self, type_id: str, prop: str | None) -> bool:
        """Like ``hides``, also for a property that names records which a label closes."""
        return type_id in self.closed or self.hides(type_id, prop)

    # ------------------------------------------------------------------ source tables
    def row(self, dataset_id: str | None, data: dict | None) -> dict:
        if dataset_id in self.tables:
            return {}
        gone = self.columns.get(dataset_id or "")
        return {k: v for k, v in (data or {}).items() if k not in gone} if gone else data or {}

    def columns_of(self, dataset_id: str, columns: list | None) -> list:
        """The table's columns, with the hidden ones marked."""
        gone = self.columns.get(dataset_id, set())
        return [{"name": c["name"], "type": c.get("type"), "hidden": True} if c["name"] in gone or dataset_id in self.tables else c
                for c in columns or []]

    def about_table(self, dataset_id: str, found: list | None) -> list:
        """What was noticed about a table, which can quote it."""
        return [] if dataset_id in self.tables else found or []

    def mapping(self, m: Any) -> dict:
        """What a column was taken for. Why can quote the values."""
        return {**m, **({"evidence": {}, "rationale": ""} if m["dataset_id"] in self.tables else {})}

    def proof(self, evidence: list | None) -> list[dict]:
        """Why a link is there. What a closed file says is left out, and not that it says something."""
        return [{k: v for k, v in e.items() if e.get("file_id") not in self.files or k not in ("snippet", "matched")} for e in evidence or []]

    # ------------------------------------------------------------------ actions and reviews
    def allows_run(self, type_id: str | None, run: dict, definition: dict | None, about: Target | None = None) -> bool:
        """``run`` is an action run, or the payload of a review task about one object.

        ``about`` is the interface the definition is written for, if any. It says what the type calls each property."""
        if self.actions & {run.get("action_name"), run.get("action"), (definition or {}).get("name")}:
            return False
        # What the run read when it was made. A rule's request also says that the rule's conditions held.
        seen = [*(run.get("reads") or []), *(p for e in run.get("effects") or [] for p in e.get("reads") or [])]
        if any(self.hides(tid, prop) for tid, prop in seen):
            return False
        # A run that kept its own list is judged by it, not by what the action became later. A rule's request may
        # be older than these lists and hold only what the rule read, so until it is applied the action counts too.
        if any("reads" in e for e in run.get("effects") or []) or (run.get("via") != "rule" and run.get("reads")):
            definition = None
        # An edit that names its own type changes or creates other records, which can hide other properties.
        for e in (*(run.get("effects") or []), *(run.get("edits") or []), *((definition or {}).get("edits") or [])):
            if e.get("object_type_id") and any(self.hides(e["object_type_id"], p) for p in (
                    e.get("property"), (e.get("only_if") or {}).get("property"), (e.get("each") or {}).get("sort_by"),
                    *(i.get("linked") for i in (e.get("each") or {}).get("inputs") or []),
                    *(v["property"] for v in e.get("values") or []))):
                return False
        # On an interface the records at the end of a shared link differ by type, so what is changed there cannot be told.
        if self and any(e["op"] == "set_linked" and not e.get("object_type_id") for e in (definition or {}).get("edits") or []):
            return False
        if any(self.hides_choice(t, p) for t, p in C.reads_chosen(definition or {})):
            return False
        gone = self.hidden.get(type_id or "")
        if not gone:
            return True
        touched = {run.get("property"), (run.get("parameters") or {}).get("property")}
        touched |= {e.get("property") for part in ("effects", "edits") for e in run.get(part) or []
                    if not e.get("object_type_id")}
        if definition:
            names = {e["property"] for part in ("edits", "notify") for e in definition.get(part) or []
                     if e.get("property") and not e.get("object_type_id")}
            names |= {p for p, _ in C.reads(definition)}
            names |= {i["property"] for k in definition.get("lookups") or [] for i in k["inputs"] if i.get("property")}
            names |= {i["property"] for e in definition.get("edits") or [] for i in (e.get("each") or e).get("inputs") or [] if i.get("property")}
            if definition.get("object_type_id") != type_id:
                own = (about.maps.get(type_id or "") if about else None) or {}
                if names - own.keys():
                    return False  # what it reads on this type cannot be told, so assume the worst
                names = {own[n] for n in names}
            touched |= names
        return not touched & gone

    def keeps(self, step: dict) -> bool:
        """Whether a change to a definition is about an action, a metric or a rule that a label hides, or asks for something in a folder that it closes."""
        op, at, body = step["op"], step["at"], step["body"]
        return bool(self.actions & {at, body.get("name") if op in ("save_action", "retire_action") else None, body.get("action")}
                    or self.measures & {at, body.get("name") if op in ("save_measure", "delete_measure") else None, body.get("rule")}
                    or op in ("save_action", "save_measure", "save_type") and at in self.folders)

    def allows_task(self, conn: Connection, task: Any) -> bool:
        p = task["payload"] or {}
        if p.get("action") in self.actions or task.get("kind") == "definition" and "op" in p and self.keeps(p):
            return False
        if not self:
            return True
        if task.get("kind") == "definition":  # open to every member, but how a value is coloured can name the value
            return not any(s["op"] == "format_property" and self.hides(s["at"], s["body"]["property"]) for s in p.get("steps") or [p])
        o = T.objects.c
        if task.get("kind") == "duplicate" and (by := (p.get("judged") or {}).get("by")):
            # That the pair is here, and how certain it is, comes from what the function read, so without that there is nothing to show.
            type_id = conn.execute(sa.select(o.object_type_id).where(o.id == p["object_ids"][0])).scalar()
            return not any(self.hides(type_id, prop) for prop in by)
        type_id = conn.execute(sa.select(o.object_type_id).where(o.id == p.get("object_id"))).scalar()
        definition = conn.execute(sa.select(T.action_types.c.definition).where(
            T.action_types.c.workspace_id == task["workspace_id"], T.action_types.c.name == p["action"])).scalar() \
            if p.get("action") else None
        about = None
        if definition and definition["object_type_id"].startswith("if_"):
            from .interfaces import target  # it builds on this module
            about = target(conn, task["workspace_id"], definition["object_type_id"])
        return self.allows_run(type_id, p, definition, about)

    def allows_effects(self, conn: Connection, run: dict) -> bool:
        return self.allows_task(conn, {"workspace_id": None, "payload": {
            "action": run["action_name"], "object_id": run["object_id"], "effects": run["effects"], "parameters": run["parameters"],
            "reads": reads(conn, run)}})

    def tasks(self, conn: Connection, rows: Any) -> list[dict]:
        """Review tasks this reader may see, each without what is hidden from them."""
        if not self and not self.folders:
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

    def page(self, conn: Connection, ws: str, q: sa.Select, skip: int, size: int) -> tuple[list[dict], bool]:
        """So many of the review tasks of ``q`` that this reader may see, after the first ``skip`` of those, and whether there are more.
        The others are left out before anything is counted: where a page ends would tell how certain a hidden pair is."""
        if not self and not self.folders:
            rows = conn.execute(q.offset(skip).limit(size + 1)).mappings().all()
            return [dict(r) for r in rows[:size]], len(rows) > size
        q = q.where(*self._judged(conn, ws))  # there can be a hundred thousand of these, so the database leaves them out
        found: list[Any] = []
        at, step = 0, max(size, 200)
        while len(found) <= skip + size:
            rows = conn.execute(q.offset(at).limit(step)).mappings().all()
            found += [r if len(found) + n >= skip else None for n, r in enumerate(
                r for r in rows if r["kind"] == "duplicate" or self.allows_task(conn, r))]
            at += step
            if len(rows) < step:
                break
        return self.tasks(conn, found[skip:skip + size]), len(found) > skip + size

    def _judged(self, conn: Connection, ws: str) -> list[Any]:
        """The conditions that leave out the pairs that ``allows_task`` refuses, because a function read something hidden for them."""
        t, o = T.review_tasks.c, T.objects.c
        by = t.payload[("judged", "by")].as_string()  # few differ: it changes only with the function
        kind = sa.select(o.object_type_id).where(o.id == t.payload[("object_ids", 0)].as_string()).correlate(T.review_tasks).scalar_subquery()
        seen = conn.execute(sa.select(kind, by).where(t.workspace_id == ws, t.kind == "duplicate", by.is_not(None)).distinct()).all()
        return [sa.or_(t.kind != "duplicate", by.is_(None), by != props, kind.is_(None), kind != tid)
                for tid, props in seen if tid and any(self.hides(tid, p) for p in json.loads(props))]

    def reasons(self, type_id: str | None, payload: dict) -> dict:
        """A duplicate suggestion without the reasons that compare hidden values."""
        gone = {" ".join(words(p)) for p in self.hidden.get(type_id or "", ())}
        if not gone:
            return payload

        def keep(text: str) -> bool:
            return not any(f" {g} " in f" {' '.join(words(text))} " for g in gone)
        shown = {k: v for k, v in payload.items() if k not in ("signs", "bits", "judged")}
        return {**shown, "reasons": [r for r in payload.get("reasons", []) if keep(r)],
                "shared_properties": [s for s in payload.get("shared_properties", []) if keep(s)]}


EVERYTHING = View()


def hidden_columns(columns: dict[str, dict], conditions: Iterable[Any], view: View) -> list[str]:
    """The columns this reader may not see, because of what they were worked out from."""
    if any(view.hides(t, p) for t, p in conditions):
        return sorted(columns)
    return sorted(n for n, c in columns.items() if any(view.hides(t, p) for t, p in c["reads"]))


def _follow(conn: Connection, ws: str, hidden: dict[str, set[str]], whole: Iterable[str] = ()) -> None:
    """Hide also what a combined table worked out from something hidden, and what was worked out from that. Of the types in ``whole``
    the names are hidden too."""
    d = T.derived_properties.c
    follows: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for tid, prop, from_type, from_prop in conn.execute(sa.select(
            d.object_type_id, d.property, d.from_type_id, d.from_property).where(d.workspace_id == ws)):
        follows[(from_type, from_prop)].append((tid, prop))
    closed = set(whole)
    todo = [(t, p) for t, props in hidden.items() for p in props] + [at for at in follows if at[0] in closed] if follows else []
    while todo:
        for tid, prop in follows.get(todo.pop(), ()):
            if prop not in hidden[tid]:
                hidden[tid].add(prop)
                todo.append((tid, prop))


def reads(conn: Connection, run: Any) -> list:
    """The (type, property) pairs behind a run that waited for approval. One that did not has them in its effects."""
    if not run["review_task_id"]:
        return []
    t = T.review_tasks.c
    return (conn.execute(sa.select(t.payload).where(t.id == run["review_task_id"])).scalar() or {}).get("reads", [])


def current_names(properties: list[dict]) -> dict[str, str]:
    """Former name -> the name now, for names that no property has today."""
    taken = {p["name"] for p in properties}
    return {w["name"]: p["name"] for p in properties for w in p.get("was", ()) if w["name"] not in taken}


def limit(conn: Connection, ws: str, type_id: str, prop: str, visible_to: str) -> None:
    """Set the lowest role that sees ``prop``. Raises ``ValueError`` where hiding it would not work."""
    # Held, so that a file that is being loaded is there before this or sees it.
    t = conn.execute(sa.select(T.object_types).where(T.object_types.c.workspace_id == ws,
                                                     T.object_types.c.id == type_id).with_for_update()).mappings().first()
    if t is None or prop not in {p["name"] for p in t["properties"]}:
        raise LookupError("Property not found")
    if visible_to != "viewer" and prop in (t["key_property"], t["title_property"], "name"):
        raise ValueError(f"{prop} names the object everywhere, including on the graph, so it cannot be hidden")
    v = T.property_visibility
    # History keeps the names it had before, so the limit covers those too.
    names = [prop, *(k for k, now in current_names(t["properties"]).items() if now == prop)]
    if visible_to != "viewer":
        labels.not_shown_by_a_link(conn, ws, type_id, set(names))
    conn.execute(v.delete().where(v.c.object_type_id == type_id, v.c.property.in_(names)))
    if visible_to == "viewer":
        return
    conn.execute(v.insert(), [{"id": T.new_id("vis"), "workspace_id": ws, "object_type_id": type_id, "property": p,
                               "visible_to": visible_to, "created_at": T.now()} for p in names])
    no_title(conn, type_id, prop)


def no_title(conn: Connection, type_id: str, prop: str, whole: Iterable[str] = ()) -> None:
    """An object without a name of its own may still carry this value as its title, and so may one that a combined table
    worked out from it. Building the title again skips what is hidden, so it does not come back.
    Records of the types in ``whole`` keep their titles: who may not know them does not see those records."""
    ws = conn.execute(sa.select(T.object_types.c.workspace_id).where(T.object_types.c.id == type_id)).scalar()
    hidden: dict[str, set[str]] = defaultdict(set, {type_id: {prop}})
    _follow(conn, ws or "", hidden)
    for tid, props in hidden.items():
        for name in props if tid not in whole else ():
            _untitle(conn, tid, name)


def _untitle(conn: Connection, type_id: str, prop: str) -> None:
    o = T.objects
    for r in conn.execute(sa.select(o.c.id, o.c.title, o.c.key_value, o.c.properties).where(
            o.c.object_type_id == type_id)).all():
        value = (r.properties or {}).get(prop)
        if value not in (None, "") and str(value)[:400] == r.title and r.title != r.key_value:
            conn.execute(o.update().where(o.c.id == r.id).values(title=r.key_value))


def renamed(conn: Connection, type_id: str, old: str, new: str) -> None:
    """A renamed property stays hidden under both names, because history keeps the old one."""
    labels.renamed(conn, type_id, old, new)
    d = T.derived_properties
    here = d.c.object_type_id == type_id
    have = {tuple(r) for r in conn.execute(sa.select(d.c.from_type_id, d.c.from_property).where(here, d.c.property == new))}
    for r in conn.execute(sa.select(d).where(here, d.c.property == old)).mappings().all():
        if (r["from_type_id"], r["from_property"]) not in have:
            conn.execute(d.insert().values({**r, "property": new}))
    v = T.property_visibility
    row = conn.execute(sa.select(v).where(v.c.object_type_id == type_id, v.c.property == old)).mappings().first()
    if row is None or conn.execute(sa.select(v.c.id).where(v.c.object_type_id == type_id, v.c.property == new)).first():
        return
    conn.execute(v.insert().values({**row, "id": T.new_id("vis"), "property": new}))


# --------------------------------------------------------------------------- the gate
_WS = "/api/dg/workspaces/{ws}"
CLEARED = {
    # Nothing here returns a property value.
    *(("GET", _WS + p) for p in ("", "/members", "/labels/mine", "/work/mine", "/notices/email", "/overview", "/batches", "/files", "/files/{fid}", "/folders", "/jobs", "/events",
                                 "/events/stream", "/merges", "/graph", "/graph/neighbors/{oid}", "/graph/path",
                                 "/graph/stats", "/actions", "/ontology", "/functions",
                                 "/ontology/interfaces/suggestion", "/ontology/types/{tid}/usage", "/ontology/links/suggestions", "/ontology/links/{lid}/over")),
    *(("POST", _WS + p) for p in ("/labels/{lid}/open", "/labels/{lid}/close", "/work/choose", "/batches", "/uploads", "/folders/files", "/folders/dashboards", "/folders/types", "/folders/measures", "/folders/actions", "/files/{fid}/finalize", "/files/{fid}/cancel",
                                  "/files/{fid}/retry", "/files/{fid}/reprocess", "/links", "/links/{lid}/remove", "/objects/{oid}/delete", "/objects/{oid}/merge",
                                  "/merges/{mid}/undo", "/notices/read", "/domain-packs/{pack}/import")),
    ("DELETE", _WS + "/measures/{name}"),
    ("PUT", _WS + "/folders"),
    ("DELETE", _WS + "/folders/{did}"),
    ("PUT", _WS + "/notices/email"),
    ("POST", _WS + "/functions/try"),
    ("PUT", _WS + "/functions"),
    ("DELETE", _WS + "/functions/{name}"),
    ("PUT", _WS + "/ontology/interfaces"),
    ("PUT", _WS + "/ontology/links/{lid}/limit"),
    *(("PUT", _WS + "/ontology" + p) for p in ("/types", "/types/{tid}/properties", "/types/{tid}/property-groups", "/links")),
    *(("DELETE", _WS + "/ontology" + p) for p in ("/types/{tid}", "/types/{tid}/properties/{name}", "/types/{tid}/property-groups/{name}", "/links/{lid}")),
    ("PUT", _WS + "/ontology/types/{tid}/format"),
    ("PUT", _WS + "/ontology/detailed-links"),
    ("DELETE", _WS + "/ontology/detailed-links/{name}"),
    ("DELETE", _WS + "/ontology/interfaces/{name}"),
    ("PUT", _WS + "/ontology/shared-properties"),
    ("DELETE", _WS + "/ontology/shared-properties/{name}"),
    # These apply the View.
    *(("GET", _WS + p) for p in ("/files/{fid}/download", "/datasets", "/datasets/{did}", "/datasets/{did}/rows",
                                 "/datasets/{did}/export.csv", "/records/{rid}/origins",
                                 "/objects", "/objects/{oid}", "/objects/{oid}/lineage", "/objects/{oid}/timeline", "/objects/{oid}/attachments", "/objects/{oid}/attachments/{aid}", "/objects/{oid}/attachments/{aid}/picture", "/reviews", "/reviews/{rid}/effect", "/search", "/audit",
                                 "/action-runs", "/action-runs/{rid}/files/{aid}", "/notices", "/action-types", "/action-types/{name}/linked", "/measures", "/measures/suggestions", "/measures/{name}",
                                 "/measures/{name}/history", "/dashboards", "/dashboards/{board}", "/ontology/formats", "/explorations", "/drafts", "/drafts/{rid}", "/sql/tables", "/sql/saved")),
    *(("POST", _WS + p) for p in ("/ask", "/objects/{oid}/properties", "/objects/{oid}/properties/together", "/objects/{oid}/attachments", "/reviews/{rid}/resolve",
                                  "/action-files", "/action-types/{name}/runs", "/action-types/{name}/worked-out", "/action-types/{name}/fits", "/action-types/{name}/form", "/action-types/{name}/choices", "/action-runs/{rid}/undo", "/explore", "/explore/export.csv", "/sql", "/sql/export.csv", "/sql/saved/{qid}/run", "/functions/{name}/ask", "/functions/run",
                                  "/explore/actions/{name}/plan", "/explore/actions/{name}/runs", "/action-runs/undo",
                                  "/drafts", "/drafts/{rid}/finish", "/drafts/{rid}/share", "/drafts/{rid}/take-back")),
    ("DELETE", _WS + "/drafts/{rid}"),
    ("DELETE", _WS + "/objects/{oid}/attachments/{aid}"),
    ("DELETE", _WS + "/drafts/{rid}/changes/{sid}"),
    ("PUT", _WS + "/measures"),
    ("PUT", _WS + "/explorations"),
    ("DELETE", _WS + "/explorations/{xid}"),
    ("PUT", _WS + "/sql/saved"),
    ("DELETE", _WS + "/sql/saved/{qid}"),
    ("POST", _WS + "/dashboards"),
    ("PUT", _WS + "/dashboards/{board}"),
    ("DELETE", _WS + "/dashboards/{board}"),
    ("PUT", _WS + "/ontology/types/{tid}/formulas"),
    ("POST", _WS + "/ontology/types/{tid}/formulas/preview"),
    ("DELETE", _WS + "/ontology/types/{tid}/formulas/{name}"),
}


# Only owners reach these, and they show no property value that a label keeps from them. An owner whom a label keeps out needs them to run the workspace.
FOR_OWNERS = {
    *(("GET", _WS + p) for p in ("/directory", "/groups", "/labels", "/work", "/ontology/types/{tid}/values", "/ontology/types/{tid}/matching", "/ontology/types/{tid}/duplicates", "/webhooks", "/outside-systems", "/function-server/file", "/agent-tokens", "/web-pages", "/library", "/library/{language}", "/packages", "/packages/{package}/versions/{number}/{language}", "/files/{fid}/impact")),
    *(("PUT", _WS + p) for p in ("/directory", "/groups", "/labels", "/folders/{did}/team", "/outside-systems", "/work", "/work/rule", "/web-pages/{pid}", "/members/{uid}/limit", "/ontology/types/{tid}/visibility", "/ontology/types/{tid}/matching", "/assistant/key")),
    *(("POST", _WS + p) for p in ("/members", "/outside-systems/try", "/function-server/look", "/function-server/add", "/webhooks", "/webhooks/{wid}/test", "/webhook-deliveries/{mid}/retry", "/agent-tokens", "/web-pages", "/packages", "/packages/{package}/versions",
                                  "/files/{fid}/load-anyway", "/ontology/types/{tid}/duplicates", "/ontology/types/{tid}/duplicates/{mrid}/undo", "/ontology/types/{tid}/rename-property")),
    *(("DELETE", _WS + p) for p in ("", "/members/{uid}", "/groups/{gid}", "/labels/{lid}", "/work/{kid}", "/webhooks/{wid}", "/outside-systems/{name}", "/agent-tokens/{tid}", "/web-pages/{pid}", "/files/{fid}", "/packages/{package}/versions/{number}",
                                    "/action-types/{aid}", "/assistant/key")),
    ("PATCH", _WS),
}
# Open to every member, and an owner needs them for these pages also when a label closes a kind of record to them.
WITH_THEM = {("GET", _WS + "/members"), ("GET", _WS + "/ontology")}


def _hides_cashflow(view: View, ws: str) -> bool:
    """Whether a field of CashFlow itself is hidden, and not only other columns that a customer may have."""
    from .cashflow_ontology import TYPE_DEFS
    from .pipeline import type_id_for
    return any(view.hides(type_id_for(ws, c), p[0]) for c, d in TYPE_DEFS.items() for p in d["properties"])


def sees_cashflow(conn: Connection, ws: str, user_id: str, role: str) -> bool:
    """What ``guard`` decides for the CashFlow pages, for a page that shows several workspaces."""
    return not Rows.load(conn, ws, user_id, role).limited and not _hides_cashflow(View.load(conn, ws, role, user_id), ws)


def guard(engine: Engine):
    """Router dependency: a route nobody cleared is closed to readers with hidden properties or limited rows."""
    def check(request: Request) -> None:
        ws = request.path_params.get("ws")
        route = request.scope.get("route")
        if not ws:
            return
        path = (request.method, getattr(route, "path_format", ""))  # "{name}", also where a name can have a slash
        user = user_from_request(engine, request)
        with engine.connect() as conn:
            role = membership(conn, ws, user)
            if role is None:
                return  # the endpoint answers 404 to strangers
            if role == "owner" and (path in FOR_OWNERS or path in WITH_THEM):
                return
            if path not in OPEN and (rows := Rows.load(conn, ws, user["id"], role)).limited:
                raise HTTPException(403, (labels.refusal(conn, ws, user["id"], role) if rows.by_label else None) or CLOSED)
            if path in CLEARED:
                return
            view = View.load(conn, ws, role, user["id"])
            if view and "/cashflow/" in route.path and not _hides_cashflow(view, ws):
                return
            why = labels.refusal(conn, ws, user["id"], role) if view else None
        if view:
            raise HTTPException(403, why or (labels.KEPT_OUT if role == "owner" else HIDDEN))
    return check
