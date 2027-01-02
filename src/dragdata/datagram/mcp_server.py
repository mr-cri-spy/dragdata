"""DataGram MCP server: one workspace's knowledge graph as tools for any MCP-capable agent.

Run it next to the database, scoped to exactly one workspace::

    DATABASE_URL=postgresql://... python -m dragdata.datagram.mcp_server --workspace ws_123

The web app serves the same tools over HTTPS with scoped tokens: see ``agent_access.py``.

This module speaks the Model Context Protocol over stdio (JSON-RPC 2.0, one message per line), so Claude
Desktop, Claude Code, Cursor and other MCP clients can launch it as a local server. It has no
dependencies beyond DataGram's own.

Safety model:

* **One workspace per process.** The workspace is fixed at start-up; no tool accepts a workspace.
* **Read tools** return the same objects, links, lineage and citations as the web app.
* **Write tools only propose.** ``datagram_propose_change`` opens a review task (kind
  ``agent_proposal``) in the workspace's review queue and records an audit event. Nothing in
  the graph changes until a person resolves the task.
* Results are bounded (``MAX_RESULT_CHARS``) so an agent cannot pull a whole tenant into context.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from datetime import date
from typing import Any, TextIO

import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.engine import Engine

from .. import __version__
from . import db as T
from . import actions as AX
from . import asking as ASK
from . import outside
from . import code_functions as CF
from . import formulas as F
from . import graphops as G
from . import impact as IM
from . import interfaces as I
from . import detailed_links, formats, link_limits, shared_properties
from . import linked as L
from . import measures as M
from . import semantic_export as SX
from . import search as S
from . import saved_sql as SQ
from . import sql as Q
from . import valid_time as V
from .ai import ask_question
from .config import Settings, load_settings
from .pipeline import _h, _open_task, jsonable
from .proposals import told_all
from .row_limits import Rows
from .visibility import View

# Since 2026-07-28 there is no handshake: every request carries its version and capabilities.
MODERN_VERSIONS = ("2026-07-28",)
META = "io.modelcontextprotocol/"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_RESULT_CHARS = 60_000
SERVER_INFO = {"name": "datagram", "title": "DataGram knowledge graph", "version": __version__}
INSTRUCTIONS = (
    "DataGram turns uploaded business files into a knowledge graph. Start with datagram_ontology to "
    "learn the object types and relationships, then search, open objects, follow links and ask for "
    "lineage. Every value can be traced to a file and row or page: cite those sources. You cannot "
    "change the graph; use datagram_propose_change to suggest a change for a person to review.")


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


_STR = {"type": "string"}
_RO = {"readOnlyHint": True, "openWorldHint": False}

TOOLS: list[dict] = [
    {"name": "datagram_ontology", "title": "Ontology",
     "description": "List the workspace's object types (with properties, keys and object counts) and link types.",
     "inputSchema": _schema({}), "annotations": _RO},
    {"name": "datagram_search", "title": "Search objects",
     "description": "Find objects by words in their title, key or property values, best match first. Every word must match, in any order; put \"double quotes\" around words to keep them together. Optionally filter by type name.",
     "inputSchema": _schema({"query": {**_STR, "minLength": 1, "maxLength": 200},
                             "type": {**_STR, "description": "Object type or interface name, e.g. Customer or Party"},
                             "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20}}, ["query"]),
     "annotations": _RO},
    {"name": "datagram_get_object", "title": "Get object",
     "description": "One object with its properties, conflicts, links and the source files behind each value. "
                    "With 'on', also the values and links that were true on that day, from files that date their rows. "
                    "Add 'known' to get the values and links for that day as DataGram held them at the end of an earlier day.",
     "inputSchema": _schema({"object_id": _STR, "on": {**_STR, "pattern": r"^\d{4}-\d{2}-\d{2}$",
                                                       "description": "A date, YYYY-MM-DD"},
                             "known": {**_STR, "pattern": r"^\d{4}-\d{2}-\d{2}$",
                                       "description": "The day whose knowledge to use, YYYY-MM-DD. Needs 'on'"}}, ["object_id"]), "annotations": _RO},
    {"name": "datagram_neighbors", "title": "Neighbours",
     "description": "Objects linked to an object, up to three hops.",
     "inputSchema": _schema({"object_id": _STR, "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 1}},
                            ["object_id"]), "annotations": _RO},
    {"name": "datagram_path", "title": "Shortest path",
     "description": "The shortest chain of links connecting two objects.",
     "inputSchema": _schema({"source_id": _STR, "target_id": _STR}, ["source_id", "target_id"]), "annotations": _RO},
    {"name": "datagram_lineage", "title": "Lineage",
     "description": "File -> row or page -> mapping -> property chain for an object's values, optionally one property.",
     "inputSchema": _schema({"object_id": _STR, "property": _STR}, ["object_id"]), "annotations": _RO},
    {"name": "datagram_ask", "title": "Ask",
     "description": "Deterministic question answering over the graph: paths between things, counts by type, totals such as "
                    "'total sales by customer in October' or 'who owes the most', conflicts, and neighbourhoods. Returns the answer, the plan it followed and cited sources.",
     "inputSchema": _schema({"question": {**_STR, "minLength": 2, "maxLength": 500}}, ["question"]),
     "annotations": _RO},
    {"name": "datagram_reviews", "title": "Review queue",
     "description": "Open (or all) review tasks: possible duplicates, conflicting values, extraction issues and "
                    "agent proposals.",
     "inputSchema": _schema({"status": {"type": "string", "enum": ["open", "all"], "default": "open"}}),
     "annotations": _RO},
    {"name": "datagram_export_ontology", "title": "Export ontology",
     "description": "The workspace ontology as OWL + SHACL in Turtle, or the Open Knowledge Format index and "
                    "object-type documents.",
     "inputSchema": _schema({"format": {"type": "string", "enum": ["turtle", "okf"], "default": "turtle"}}),
     "annotations": _RO},
    {"name": "datagram_propose_change", "title": "Propose a change",
     "description": "Suggest a correction (a property value, a merge, a new link, an ontology change) for a person "
                    "to review. It is added to the review queue and changes nothing by itself. When a person approves "
                    "it, set_property, merge_objects and add_link are applied; ontology and other are advice only.",
     "inputSchema": _schema({
         "title": {**_STR, "minLength": 3, "maxLength": 200},
         "change": {"type": "string", "enum": ["set_property", "merge_objects", "add_link", "ontology", "other"]},
         "rationale": {**_STR, "minLength": 10, "maxLength": 2000,
                       "description": "Why, citing the sources (file, row or page) you relied on"},
         "object_id": _STR, "property": _STR, "value": {"description": "Proposed value, if any"},
         "related_object_id": {**_STR, "description": "The other object of a merge or a link. A merge keeps object_id"},
         "link_name": {**_STR, "maxLength": 100, "description": "What the new link means, e.g. supplies"}},
         ["title", "change", "rationale"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False}},
    {"name": "datagram_measures", "title": "Metrics and rules",
     "description": "Get the metrics and rules this workspace has defined, with their current results. Use these "
                    "numbers instead of adding up objects yourself. Pass a name to also get the objects behind it. "
                    "With a name, 'on' gives the value at the end of a past day and 'days' how it moved up to today.",
     "inputSchema": _schema({"name": {**_STR, "description": "One metric or rule, by name"},
                             "on": {**_STR, "description": "A past day as YYYY-MM-DD"},
                             "days": {"type": "integer", "minimum": 2, "maximum": 730,
                                      "description": "Also return the history over this many days"}}),
     "annotations": _RO},
    {"name": "datagram_sql", "title": "Query with SQL",
     "description": "Answer a question that needs joining, grouping or adding up objects with one read-only SQL query (SQLite "
                    "dialect). Call it without a query first to get the tables: one for each object type, interface and link type, "
                    "with their columns, and the queries that the team saved. If one of those answers the question, run it by its name; its text comes with the answer. Every object has _id and _title, and a link table has from_id and to_id. "
                    "Read the notes that come with the rows. If a metric in datagram_measures already answers the question, use that.",
     "inputSchema": _schema({"query": {**_STR, "minLength": 1, "maxLength": Q.MAX_QUERY, "description": "One SELECT. Leave it out to get the tables. An input is a colon with a name, such as :since"},
                             "saved": {**_STR, "description": "The name of a saved query to run instead"},
                             "inputs": {"type": "object", "description": "A value for each input of the query, by name without the colon",
                                        "additionalProperties": {"type": ["string", "number", "boolean"]}},
                             "limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 100}}),
     "annotations": _RO},
    {"name": "datagram_function", "title": "Ask a function",
     "description": "Ask one of the functions that the workspace's owners wrote, such as what a customer still owes. Call it without a name "
                    "first to get them, with their inputs and what they give. The answer is a value or a list of records, and names the "
                    "records that the function looked at. It changes nothing.",
     "inputSchema": _schema({"name": {**_STR, "description": "The function's name. Leave it out to get the list"},
                             "inputs": {"type": "object", "description": "A value for each input, by name. For a record, its object id. A date is YYYY-MM-DD",
                                        "additionalProperties": {"type": ["string", "number", "boolean", "array", "null"]}}}),
     "annotations": _RO},
    {"name": "datagram_actions", "title": "List actions",
     "description": "List the business actions this workspace has defined, with the object types each applies to, "
                    "its input schema and the checks that must pass. Prefer these over datagram_propose_change.",
     "inputSchema": _schema({"type": {**_STR, "description": "Only actions for this object type or interface name"}}),
     "annotations": _RO},
    {"name": "datagram_usage", "title": "What uses this",
     "description": "What depends on an object type or one of its properties: the source columns that feed it, and every "
                    "interface, metric, rule, action and automatic request that reads or sets it. Check this before "
                    "proposing an ontology change.",
     "inputSchema": _schema({"type": {**_STR, "description": "Object type name"},
                             "property": {**_STR, "description": "Only this property"}}, ["type"]),
     "annotations": _RO},
    {"name": "datagram_submit_action", "title": "Submit an action",
     "description": "Fill in one of the workspace's actions for an object. Inputs and checks are validated now; a "
                    "person then approves or rejects it, and nothing changes before that.",
     "inputSchema": _schema({"action": {**_STR, "description": "The action's name from datagram_actions"},
                             "object_id": {**_STR, "description": "The object to run it on. Leave it out for an action with needs_object false"},
                             "parameters": {"type": "object", "description": "Values matching the action's input schema"},
                             "rationale": {**_STR, "minLength": 10, "maxLength": 500,
                                           "description": "Why, citing the sources you relied on"}},
                            ["action", "rationale"]),
     "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False}},
]

PART_TOOLS = frozenset({"datagram_ontology", "datagram_search", "datagram_get_object", "datagram_neighbors"})
PART = "A security label closes a kind of record here, so agents get the other kinds, one record at a time, and nothing worked out over all of them"
WRITE_TOOLS = frozenset(t["name"] for t in TOOLS if not t["annotations"]["readOnlyHint"])


class ToolError(Exception):
    """An error the agent should see as a tool result (isError), not as a protocol failure."""


class DataGramMCP:
    def __init__(self, engine: Engine, workspace_id: str, settings: Settings | None = None, actor: str = "mcp-agent",
                 read_only: bool = False):
        self.engine = engine
        self.ws = workspace_id
        self.settings = settings or load_settings()
        self.actor = actor
        self.tools = [t for t in TOOLS if not (read_only and t["name"] in WRITE_TOOLS)]
        with engine.connect() as conn:
            if conn.execute(sa.select(T.workspaces.c.id).where(T.workspaces.c.id == workspace_id)).first() is None:
                raise SystemExit(f"Workspace {workspace_id!r} not found")
        self.handlers: dict[str, Callable[[dict], Any]] = {
            "datagram_ontology": self.ontology, "datagram_search": self.search,
            "datagram_get_object": self.get_object, "datagram_neighbors": self.neighbors,
            "datagram_path": self.path, "datagram_lineage": self.lineage, "datagram_ask": self.ask,
            "datagram_reviews": self.reviews, "datagram_export_ontology": self.export,
            "datagram_propose_change": self.propose, "datagram_measures": self.measures,
            "datagram_sql": self.sql, "datagram_function": self.function, "datagram_actions": self.actions, "datagram_usage": self.usage,
            "datagram_submit_action": self.submit_action}

    # ------------------------------------------------------------------ tools
    def _part(self, conn, rows: Rows) -> dict:
        """The types and links that are left when a label closes whole kinds of records. What is written about several types at once can
        name a closed one, so it is left out."""
        types, view = {t["id"]: t for t in G._type_map(conn, self.ws).values() if t["id"] in rows.types}, View.load(conn, self.ws)
        counts = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count()).where(
            T.objects.c.workspace_id == self.ws, rows.where()).group_by(T.objects.c.object_type_id)).all())
        return {"object_types": [{**{k: t[k] for k in ("id", "name", "key_property", "title_property", "status")}, "objects": counts.get(t["id"], 0),
                                  "properties": [{"name": p["name"], "type": p.get("type")} for p in t["properties"] if not view.hides(t["id"], p["name"])]}
                                 for t in types.values()],
                "link_types": [{"name": lt["name"], "from": types[lt["source_type_id"]]["name"], "to": types[lt["target_type_id"]]["name"]}
                               for lt in G._link_type_map(conn, self.ws).values()
                               if lt["status"] != "rejected" and {lt["source_type_id"], lt["target_type_id"]} <= types.keys()],
                "note": PART}

    def ontology(self, _: dict) -> dict:
        with self.engine.connect() as conn:
            if (rows := Rows.load(conn, self.ws, None, "viewer")).limited:
                return self._part(conn, rows)
            types, view = G._type_map(conn, self.ws), View.load(conn, self.ws)
            ltypes = G._link_type_map(conn, self.ws)
            shapes = I.list_interfaces(conn, self.ws)
            held, detailed = link_limits.in_words(conn, self.ws), detailed_links.in_words(conn, self.ws)
            written = [{"use": use, "what": what} for _, use, what in CF.own(conn, self.ws).values()] + CF.for_a_record(conn, self.ws)
            made, shared = F.listed(conn, self.ws), shared_properties.described(conn, self.ws)
            counts = dict(conn.execute(sa.select(T.objects.c.object_type_id, sa.func.count()).where(
                T.objects.c.workspace_id == self.ws, T.objects.c.status == "active")
                .group_by(T.objects.c.object_type_id)).all())
        return {"object_types": [{"id": t["id"], "name": t["name"], "key_property": t["key_property"],
                                  "title_property": t["title_property"], "status": t["status"],
                                  "objects": counts.get(t["id"], 0),
                                  "properties": [{"name": p["name"], "type": p.get("type"),
                                                  **({"description": p["description"]} if p.get("description") else {}),
                                                  **({"shared": True, "description": shared[t["id"], p["name"]]} if (t["id"], p["name"]) in shared else {}),
                                                  **({"group": p["group"]["name"]} if p.get("group") else {}),
                                                  **({"unit": said} if (said := formats.in_words(p.get("format") or {})) else {})}
                                                 for p in view.described(t["id"], t["properties"])],
                                  "calculated_properties": [{k: f[k] for k in ("name", "type", "formula", "description")}
                                                            for f in made.get(t["id"], []) if not f["problem"]],
                                  "linked_records": [{"name": x["use"], "type": x["type"], "link": x["link"]} for x in L.names(L.ends(types, ltypes.values(), t["id"]))]}
                                 for t in types.values() if t["status"] != "rejected"],
                "interfaces": [{"name": i["name"], "description": i["description"], "properties": i["properties"],
                                "extends": [x["name"] for x in shapes if x["id"] in i["extends"]],
                                "types": {types[x["object_type_id"]]["name"]: x["properties"] for x in i["implementations"]},
                                "links": {n["name"]: {types[x["object_type_id"]]["name"]: ltypes[x["links"][n["name"]]["link_type_id"]]["name"]
                                                      for x in i["implementations"] if n["name"] in x["links"]} for n in i["links"]},
                                "link_rules": {n["name"]: rule for n in i["links"] if (rule := I.in_words(n, types, shapes))}}
                               for i in shapes if i["problem"] is None],
                "interfaces_to_repair": [{"name": i["name"], "problem": i["problem"]} for i in shapes if i["problem"]],
                "links_with_details": detailed,
                "functions_in_code": written,
                "link_types": [{"name": lt["name"], "from": types.get(lt["source_type_id"], {}).get("name"),
                                "to": types.get(lt["target_type_id"], {}).get("name"), "via": lt["via_property"],
                                "why": lt["rationale"], "limit": held.get(lt["id"])} for lt in ltypes.values() if lt["status"] != "rejected"]}

    def search(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            types, within = G._type_map(conn, self.ws), None
            view, seen = View.load(conn, self.ws), Rows.load(conn, self.ws, None, "viewer")
            if seen.limited:
                types = {i: t for i, t in types.items() if i in seen.types}
            if a.get("type"):
                tid = next((t["id"] for t in types.values() if t["name"].lower() == str(a["type"]).lower()), None)
                shape = None if tid or seen.limited else I.named(conn, self.ws, str(a["type"]))
                if tid is None and shape is None:
                    raise ToolError(f"Unknown object type {a['type']!r}; call datagram_ontology for the list")
                within = T.objects.c.object_type_id.in_(shape.type_ids if shape else [tid])
            elif seen.limited:
                within = T.objects.c.object_type_id.in_(sorted(seen.types))
            rows = S.find(conn, self.ws, str(a["query"]), view, int(a.get("limit") or 20), within=within)
        return {"query": a["query"], "results": [
            {**G.node_view(r, types), "properties": view.props(r.object_type_id, r.properties)} for r in rows]}

    def get_object(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            view, on, known = View.load(conn, self.ws), a.get("on"), a.get("known")
            for x in (on, known):
                if x and V.day(x) != x:
                    raise ToolError(f"{x!r} is not a date")
            if known and not on:
                raise ToolError("Give the day it is about in 'on' as well")
            rows = Rows.load(conn, self.ws, None, "viewer")
            if rows.limited and known:  # it may have been merged with one that is closed now
                raise ToolError(PART)
            d = G.object_detail(conn, self.ws, a["object_id"], view, rows)
            if d is not None:
                d["calculated"] = F.on_object(conn, self.ws, d, view, rows)
                d["detailed_links"] = detailed_links.on_object(conn, self.ws, a["object_id"], d["object"]["type_id"], view, rows)
            if d is not None and on:
                d["on"] = (V.timeline(conn, self.ws, a["object_id"], on, view, known and date.fromisoformat(known), rows) or {}).get("on")
        if d is None:
            raise ToolError("Object not found in this workspace")
        d.pop("versions", None)
        return d

    def neighbors(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            rows, o = Rows.load(conn, self.ws, None, "viewer"), T.objects.c
            if conn.execute(sa.select(o.id).where(o.workspace_id == self.ws, o.id == a["object_id"], rows.where())).first() is None:
                raise ToolError("Object not found in this workspace")  # the same for one that is there and closed
            return G.neighbors(conn, self.ws, a["object_id"], int(a.get("depth") or 1), limit=100, rows=rows)

    def path(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            self._require(conn, a["source_id"])
            self._require(conn, a["target_id"])
            return G.shortest_path(conn, self.ws, a["source_id"], a["target_id"], View.load(conn, self.ws))

    def lineage(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            d = G.lineage(conn, self.ws, a["object_id"], a.get("property"), View.load(conn, self.ws))
        if not d:
            raise ToolError("Object not found in this workspace")
        for c in d["chains"]:
            if c.get("record"):
                c["record"].pop("raw", None)  # values are already in the chain; keep results small
        return d

    def ask(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            # Never sends workspace data to an external model from here: the agent is the model.
            return ask_question(conn, self.ws, a["question"], self.settings, allow_external=False,
                                view=View.load(conn, self.ws))

    def reviews(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            q = sa.select(T.review_tasks).where(T.review_tasks.c.workspace_id == self.ws, T.review_tasks.c.status.notin_(T.UNSUBMITTED))
            if (a.get("status") or "open") == "open":
                q = q.where(T.review_tasks.c.status == "open")
            view = View.load(conn, self.ws)
            rows = [told_all(conn, self.ws, r, "viewer", view)
                    for r in view.page(conn, self.ws, q.order_by(T.review_tasks.c.created_at.desc(), T.review_tasks.c.id), 0, 50)[0]]
        return {"items": [{"id": r["id"], "kind": r["kind"], "status": r["status"], "title": r["title"],
                           "payload": r["payload"]} for r in rows]}

    def export(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            if (a.get("format") or "turtle") == "okf":
                files = SX.okf_bundle(conn, self.ws, View.load(conn, self.ws))
                keep = {p: t for p, t in files.items() if p == "index.md" or p.startswith("object-types/")}
                return {"format": "okf", "okf_version": SX.OKF_VERSION, "files": keep}
            return {"format": "turtle", "turtle": SX.ontology_turtle(conn, self.ws, view=View.load(conn, self.ws))}

    def propose(self, a: dict) -> dict:
        payload = {k: a.get(k) for k in ("change", "rationale", "object_id", "property", "value", "related_object_id",
                                         "link_name")
                   if a.get(k) is not None}
        payload["proposed_by"] = self.actor
        with self.engine.begin() as conn:
            for key in ("object_id", "related_object_id"):
                if a.get(key):
                    self._require(conn, a[key])
            try:
                AX.check_proposal(conn, self.ws, payload, View.load(conn, self.ws))
            except AX.ActionError as exc:
                raise ToolError(str(exc)) from exc
            fp = "proposal:" + _h(json.dumps(jsonable(payload), sort_keys=True), n=24)
            created = _open_task(conn, self.ws, "agent_proposal", fp, str(a["title"])[:400], jsonable(payload))
            task = conn.execute(sa.select(T.review_tasks.c.id).where(
                T.review_tasks.c.workspace_id == self.ws, T.review_tasks.c.fingerprint == fp)).scalar()
            if created:
                conn.execute(T.audit_events.insert().values(
                    workspace_id=self.ws, actor_id=None, action="mcp.proposal_created", target=task,
                    detail=jsonable({"actor": self.actor, "change": a["change"]}), created_at=T.now()))
        return {"review_task_id": task, "created": created, "status": "open",
                "note": "Proposed only. A workspace editor decides in the review queue; the graph is unchanged."}

    @staticmethod
    def _saved(items: list[dict]) -> list[dict]:
        """Every name, and what else fits. The query itself comes with its answer."""
        room, out = MAX_RESULT_CHARS // 4, []
        for s in items:
            full = {k: s[k] for k in ("name", "description", "inputs")}
            room -= len(json.dumps(full))
            out.append(full if room > 0 else {"name": s["name"]})
        return out

    def sql(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            view = View.load(conn, self.ws)
            if a.get("query") and a.get("saved"):
                raise ToolError("Give a query or the name of a saved one, not both")
            if not a.get("query") and not a.get("saved"):
                return {"tables": [{"write": t["write"], "kind": t["kind"], **{k: t[k] for k in ("from", "to") if k in t},
                                    "columns": {c["write"]: c["type"] or "text" for c in t["columns"]}} for t in Q.listed(conn, self.ws, view)],
                        "saved": self._saved(SQ.listed(conn, self.ws, view, editor=False))}
            try:
                given = SQ.Filled(inputs=a.get("inputs") or {}).inputs
                question = SQ.question(conn, self.ws, view, str(a["saved"]), given, by="name") if a.get("saved") else \
                    Q.Question(conn, self.ws, str(a["query"]), view, given)
            except ValidationError as exc:
                raise ToolError("Each input is one text, number, or true or false") from exc
            except AX.ActionError as exc:
                raise ToolError(str(exc)) from exc
        with question:
            try:
                return {**question.answer(int(a.get("limit") or 100), MAX_RESULT_CHARS // 2), **({"query": question.query} if a.get("saved") else {})}
            except AX.ActionError as exc:
                raise ToolError(str(exc)) from exc

    def measures(self, a: dict) -> dict:
        name, past = a.get("name"), None
        if (a.get("on") or a.get("days")) and not name:
            raise ToolError("Give the name of the metric or rule whose past you want")
        try:
            day = date.fromisoformat(a["on"]) if a.get("on") else None
        except ValueError as exc:
            raise ToolError("'on' must be a day as YYYY-MM-DD") from exc
        with self.engine.connect() as conn:
            view = View.load(conn, self.ws)
            items = M.list_measures(conn, self.ws, view, name, sample=50 if name else 0, day=day)
            if items and a.get("days"):
                try:
                    past = M.history(conn, self.ws, name, view, a["days"])
                except AX.ActionError as exc:
                    raise ToolError(str(exc)) from exc
        if a.get("name") and not items:
            raise ToolError(f"There is no metric or rule named {a['name']!r}")
        out: dict = {"measures": [{**m, "summary": M.say(m)} for m in items]}
        return {**out, "history": {**past, "summary": M.say_history(past)}} if past else out

    def function(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            if not a.get("name"):
                return {"functions": [{k: v for k, v in CF._described(f).items() if k != "on_records"} | {"name": f.name} for f in ASK.offered(conn, self.ws)]}
            try:
                return ASK.ask(conn, self.ws, a["name"], ASK.AskBody(inputs=a.get("inputs") or {}).inputs, View.load(conn, self.ws))
            except ValidationError as exc:
                raise ToolError("Each input is a text, a number, yes or no, or a list of these") from exc
            except AX.ActionError as exc:
                raise ToolError(str(exc)) from exc

    def actions(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            items = AX.list_action_types(conn, self.ws, View.load(conn, self.ws))
        want = str(a.get("type") or "").lower()
        return {"actions": [{"name": d["name"], "title": d["title"], "description": d["description"],
                             "object_type": d["object_type"], "object_types": d["applies_to_names"],
                             "needs_object": d["starts_from"] == "object",
                             "input_schema": AX.parameter_schema(d),
                             "checks": [c["message"] for c in d["checks"]],
                             **({"a_function_decides": d["by_function"]["about"] or d["by_function"]["name"]} if d["by_function"] else {}),
                             "looks_up": [k["label"] or k["name"] for k in d.get("lookups", ())],
                             "also_changes": [f"{x['property']} of each {x['type']} linked by {x['then']['link'] if x['then'] else x['link']}"
                                              + (f" to every {x['then']['type']} that is linked by {x['link']}" if x["then"] else "")
                                              for x in d["also_changes"]],
                             **({"deletes": "the object it is run on"} if d["deletes"] else {}),
                             **({"removes_links": [f"{x['link']} to the object in {x['parameter']}" for x in d["unlinks"]]} if d["unlinks"] else {}),
                             "creates": [f"one {x['type']}{' linked by ' + x['link'] if x['link'] else ''}, with {', '.join(x['properties']) or 'no values'}"
                                         + (f". If one has the number in {x['or_changes']} already, that one is changed" if x["or_changes"] else "")
                                         for x in d["creates"]]}
                            for d in items if d["applies_to"] and (not want or want in {
                                str(n).lower() for n in (d["object_type"], *d["applies_to_names"])})]}

    def usage(self, a: dict) -> dict:
        with self.engine.connect() as conn:
            tid = next((t["id"] for t in G._type_map(conn, self.ws).values() if t["name"].lower() == str(a["type"]).lower()), None)
            found = IM.usage(conn, self.ws, tid) if tid else None
        if found is None:
            raise ToolError(f"Unknown object type {a['type']!r}; call datagram_ontology for the list")
        if prop := a.get("property"):
            if prop not in found["properties"]:
                raise ToolError(f"{prop!r} is not a property of {found['type']['name']}")
            found["fed_by"] = [r for r in found["fed_by"] if r["property"] == prop]
            found["used_by"] = [{**u, "reads": r} for u in found["used_by"] if (r := [x for x in u["reads"] if x["property"] == prop])]
        return found

    def submit_action(self, a: dict) -> dict:
        params = a.get("parameters") or {}
        if not isinstance(params, dict):
            raise ToolError("parameters must be an object")
        try:
            with self.engine.begin() as conn:
                run = AX.submit(conn, self.ws, str(a["action"]), str(a["object_id"]) if a.get("object_id") else None, params, submitted_by=self.actor,
                                user=None, role=None, view=View.load(conn, self.ws), note=str(a["rationale"])[:500])
                if not run["repeated"]:
                    conn.execute(T.audit_events.insert().values(
                        workspace_id=self.ws, actor_id=None, action="mcp.action_submitted", target=run["id"],
                        detail=jsonable({"actor": self.actor, "action": a["action"]}), created_at=T.now()))
        except AX.ActionError as exc:
            raise ToolError(str(exc)) from exc
        return {"run_id": run["id"], "review_task_id": run["review_task_id"], "status": run["status"],
                "created": not run["repeated"],
                "note": "Waiting for a person to approve it in the review queue; the graph is unchanged."}

    def _require(self, conn, oid: str) -> None:
        if conn.execute(sa.select(T.objects.c.id).where(T.objects.c.workspace_id == self.ws,
                                                         T.objects.c.id == oid)).first() is None:
            raise ToolError(f"Object {oid!r} not found in this workspace")

    # --------------------------------------------------------------- protocol
    def handle(self, msg: dict) -> dict | None:
        """Handle one JSON-RPC message; return the response, or None for a notification."""
        mid = msg.get("id")
        method = msg.get("method")
        if mid is None:  # notifications (initialized, cancelled, ...) need no answer
            return None
        if is_modern(msg):
            return self._handle_modern(mid, msg)
        try:
            if method == "initialize":
                asked = (msg.get("params") or {}).get("protocolVersion")
                version = asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
                result: dict = {"protocolVersion": version, "capabilities": {"tools": {"listChanged": False}},
                                "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tools}
            elif method == "tools/call":
                result = self.call_tool((msg.get("params") or {}).get("name"),
                                        (msg.get("params") or {}).get("arguments") or {})
            else:
                return _error(mid, -32601, f"Method not found: {method}")
        except Exception as exc:  # pragma: no cover - defensive: never crash the stdio loop
            return _error(mid, -32603, f"Internal error: {type(exc).__name__}")
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _handle_modern(self, mid, msg: dict) -> dict:
        """Protocol 2026-07-28 and later: each request stands alone, and results say what they are."""
        params = msg.get("params") or {}
        meta = params.get("_meta")
        version = meta.get(META + "protocolVersion") if isinstance(meta, dict) else None
        if not isinstance(version, str) or not isinstance(meta.get(META + "clientCapabilities"), dict):
            return _error(mid, -32602, f"params._meta needs {META}protocolVersion and {META}clientCapabilities")
        if version not in MODERN_VERSIONS:
            return unsupported_version(mid, version)
        try:
            if msg.get("method") == "server/discover":
                result: dict = {"supportedVersions": [*MODERN_VERSIONS, *PROTOCOL_VERSIONS],
                                "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS}
            elif msg.get("method") == "tools/list":
                result = {"tools": self.tools}
            elif msg.get("method") == "tools/call":
                result = self.call_tool(params.get("name"), params.get("arguments") or {})
            else:
                return _error(mid, -32601, f"Method not found: {msg.get('method')}")
        except Exception as exc:  # pragma: no cover - defensive: never crash the stdio loop
            return _error(mid, -32603, f"Internal error: {type(exc).__name__}")
        if msg["method"] != "tools/call":
            result.update(ttlMs=300_000, cacheScope="private")  # the tool list depends on who asks
        return {"jsonrpc": "2.0", "id": mid,
                "result": {"resultType": "complete", **result, "_meta": {META + "serverInfo": SERVER_INFO}}}

    def call_tool(self, name: str | None, args: dict) -> dict:
        handler = self.handlers.get(name) if isinstance(name, str) else None
        spec = next((t for t in self.tools if t["name"] == name), None)
        if handler is None or spec is None:
            return _tool_result({"error": f"Unknown tool {name!r}"}, error=True)
        if not isinstance(args, dict):
            return _tool_result({"error": "arguments must be an object"}, error=True)
        missing = [k for k in spec["inputSchema"]["required"] if args.get(k) in (None, "")]
        unknown = [k for k in args if k not in spec["inputSchema"]["properties"]]
        if missing or unknown:
            return _tool_result({"error": f"Missing {missing}" if missing else f"Unknown arguments {unknown}"},
                                error=True)
        for key, value in args.items():
            wrong = _invalid(value, spec["inputSchema"]["properties"][key])
            if wrong and value is not None:
                return _tool_result({"error": f"{key} {wrong}"}, error=True)
        if name not in PART_TOOLS:
            with self.engine.connect() as conn:
                if Rows.load(conn, self.ws, None, "viewer").limited:
                    return _tool_result({"error": PART}, error=True)
        try:
            with outside.for_a_program():
                return _tool_result(handler(args))
        except ToolError as exc:
            return _tool_result({"error": str(exc)}, error=True)


_JSON_TYPES: dict[str, tuple[type, ...]] = {"string": (str,), "integer": (int,), "number": (int, float),
                                            "boolean": (bool,), "object": (dict,), "array": (list,)}


def _invalid(value: Any, schema: dict) -> str | None:
    """Why the value breaks the limits its tool declares, or None. Covers the keywords TOOLS uses."""
    kind = schema.get("type")
    if kind and (not isinstance(value, _JSON_TYPES[kind]) or (isinstance(value, bool) and kind != "boolean")):
        return f"must be of type {kind}"
    if "enum" in schema and value not in schema["enum"]:
        return f"must be one of {schema['enum']}"
    if isinstance(value, str) and not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 4000):
        return f"must have {schema.get('minLength', 0)} to {schema.get('maxLength', 4000)} characters"
    if isinstance(value, (int, float)) and not (schema.get("minimum", value) <= value <= schema.get("maximum", value)):
        return f"must be from {schema.get('minimum', 'any')} to {schema.get('maximum', 'any')}"
    return None


def _tool_result(data: Any, error: bool = False) -> dict:
    text = json.dumps(jsonable(data), ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + "\n… [truncated: narrow the query]"
    out: dict = {"content": [{"type": "text", "text": text}], "isError": error}
    if not error and isinstance(data, dict) and len(text) <= MAX_RESULT_CHARS:
        out["structuredContent"] = jsonable(data)
    return out


def is_modern(msg: dict) -> bool:
    meta = (msg.get("params") or {}).get("_meta")
    return msg.get("method") == "server/discover" or (isinstance(meta, dict) and META + "protocolVersion" in meta)


def unsupported_version(mid, asked: str) -> dict:
    out = _error(mid, -32022, "Unsupported protocol version")
    out["error"]["data"] = {"supported": [*MODERN_VERSIONS, *PROTOCOL_VERSIONS], "requested": asked[:40]}
    return out


def _error(mid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}


def serve(server: DataGramMCP, stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            stdout.write(json.dumps(_error(None, -32700, "Parse error")) + "\n")
            stdout.flush()
            continue
        batch = msg if isinstance(msg, list) else [msg]
        for m in batch:
            if not isinstance(m, dict):
                continue
            resp = server.handle(m)
            if resp is not None:
                stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                stdout.flush()


def connected(settings: Settings) -> Engine:
    """The database as the web app opens it, so that a function which asks another system can read its key."""
    engine = T.make_engine(settings.database_url)
    engine.update_execution_options(datagram_settings=settings)
    return engine


def main(argv: list[str] | None = None) -> None:  # pragma: no cover - process entry point
    p = argparse.ArgumentParser(description="DataGram MCP server (stdio), scoped to one workspace")
    p.add_argument("--workspace", required=True, help="Workspace id, e.g. ws_123")
    p.add_argument("--actor", default="mcp-agent", help="Name recorded on proposals and audit events")
    args = p.parse_args(argv)
    settings = load_settings()
    engine = connected(settings)
    try:
        server = DataGramMCP(engine, args.workspace, settings, args.actor)
    except sa.exc.DBAPIError as exc:
        # Without DATABASE_URL the settings fall back to an empty local SQLite file.
        raise SystemExit("Cannot read a DataGram database: set DATABASE_URL to the one the web app uses "
                         f"({type(exc.orig).__name__})") from None
    serve(server)


if __name__ == "__main__":  # pragma: no cover
    main()
