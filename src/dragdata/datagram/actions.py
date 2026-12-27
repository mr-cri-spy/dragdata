"""Governed actions: every change a person or an agent makes to the graph runs through here.

Two layers:

* **Edits** (:func:`set_property`, :func:`add_link`, :func:`merge`, :func:`undo_effects`): the
  primitive changes. One action can also set a property on every record linked to its object, or create
  a record (:mod:`.creation`). Each returns an *effect* that says how to undo it.
* **Action types**: named, versioned definitions a workspace owns. A definition declares typed
  parameters, checks that must pass, the edits to make, the role needed and whether a second
  person must approve. Definitions are data, never code, so nothing here evaluates an expression.

Every submission is stored as a run with its inputs, effects and decision. An agent can only
submit: its runs always wait for a person, whatever the definition says.
"""
from __future__ import annotations

import re
from contextlib import nullcontext
from collections.abc import Collection, Sequence
from datetime import date
from decimal import Context, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from . import knowledge, link_history, link_limits
from . import webhooks as W
from .auth import ROLES
from .pipeline import _record_ontology_change, ensure_link_type, jsonable, recompute_objects
from .visibility import EVERYTHING, View, current_names

if TYPE_CHECKING:
    from .interfaces import Target


class ActionError(ValueError):
    """A change that cannot be made. ``status`` is the HTTP status the API should answer with."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class LinkedError(ActionError):
    """Refused because of the linked records, which can change while the object itself does not."""


# --------------------------------------------------------------------------- primitive edits
def _object(conn: Connection, ws: str, oid: str | None):
    # Locked (on PostgreSQL) so a check and the edit that relies on it cannot be split by another writer.
    row = conn.execute(sa.select(T.objects).where(
        T.objects.c.workspace_id == ws, T.objects.c.id == oid, T.objects.c.status == "active").with_for_update()).first()
    if row is None:
        raise ActionError("Object not found in this workspace, or it has been merged", 404)
    return row


def _check_property(conn: Connection, type_id: str, prop: str | None) -> None:
    t = conn.execute(sa.select(T.object_types).where(T.object_types.c.id == type_id)).mappings().one()
    if prop not in {p["name"] for p in t["properties"]}:
        raise ActionError(f"{prop!r} is not a property of {t['name']}")
    if prop == t["key_property"]:
        raise ActionError("The identity key cannot be edited; merge objects instead")


def set_property(conn: Connection, ws: str, oid: str, prop: str, value: Any, actor: str, note: str = "") -> dict:
    """Assert a value by hand. Other values stay as inactive history."""
    obj = _object(conn, ws, oid)
    _check_property(conn, obj.object_type_id, prop)
    replaced = knowledge.stop(conn, ws, T.assertions.c.object_id == oid, T.assertions.c.property == prop)
    aid = T.new_id("as")
    conn.execute(T.assertions.insert().values(
        id=aid, workspace_id=ws, object_id=oid, original_object_id=oid, property=prop, value=jsonable(value),
        record_id=None, file_id=None, source_column=None, transform="manual_edit",
        location={"actor": actor, "note": note}, active=True, created_at=T.now()))
    recompute_objects(conn, ws, {oid}, None, f"edited by {actor}")
    return {"op": "set_property", "object_id": oid, "property": prop, "value": jsonable(value),
            "previous": jsonable((obj.properties or {}).get(prop)), "assertion_id": aid, "replaced": replaced}


def add_link(conn: Connection, ws: str, source_id: str, target_id: str, name: str, actor: str) -> dict:
    s, t = _object(conn, ws, source_id), _object(conn, ws, target_id)
    if s.id == t.id:
        raise ActionError("An object cannot be linked to itself")
    lt = ensure_link_type(conn, ws, s.object_type_id, t.object_type_id, f"manual:{name}"[:120], name,
                          f"Created manually by {actor}", status="approved")
    return {"op": "add_link", "link_id": connect(conn, ws, lt, s.id, t.id, actor), "source_id": s.id, "target_id": t.id,
            "name": name}


def connect(conn: Connection, ws: str, lt: str, source_id: str, target_id: str, actor: str) -> str:
    """Join two objects by hand with a link of type ``lt``, bringing back one that was removed."""
    evidence = [{"actor": actor, "manual": True}]
    # Found by its ends, not its id: a merge can have moved an existing link onto these objects.
    row = conn.execute(sa.select(T.links.c.id, T.links.c.status).where(
        T.links.c.link_type_id == lt, T.links.c.source_id == source_id, T.links.c.target_id == target_id)).first()
    lid = row.id if row else f"lnk_{G._h(lt, source_id, target_id)}"
    if row is not None and row.status == "active":
        raise ActionError("This link already exists", 409)
    if why := link_limits.problem(conn, ws, lt, source_id, target_id):
        raise ActionError(why, 409)
    if row is not None:
        link_history.changing_ids(conn, [lid])
        conn.execute(T.links.update().where(T.links.c.id == lid).values(status="active", evidence=evidence,
                                                                        updated_at=T.now()))
    else:
        conn.execute(T.links.insert().values(
            id=lid, workspace_id=ws, link_type_id=lt, source_id=source_id, target_id=target_id, status="active",
            evidence=evidence, created_at=T.now(), updated_at=T.now()))
    return lid


def merge(conn: Connection, ws: str, survivor: str, other: str, actor_id: str, task: str | None = None) -> dict:
    try:
        res = G.merge_objects(conn, ws, survivor, other, actor_id, task)
    except LookupError as exc:
        raise ActionError(str(exc), 404) from exc
    except ValueError as exc:
        raise ActionError(str(exc)) from exc
    return {"op": "merge_objects", **res}


def undo_effects(conn: Connection, ws: str, effects: list[dict], actor: str) -> None:
    """Reverse a run, newest effect first. Refuses when a later change built on it."""
    for e in reversed(effects):
        if e["op"] == "set_property":
            obj = _object(conn, ws, e["object_id"])
            mine = conn.execute(sa.select(T.assertions.c.active).where(T.assertions.c.id == e["assertion_id"])).scalar()
            if not mine:
                raise ActionError(f"{e['property']} on {obj.title} was changed again later; undo that change first", 409)
            knowledge.stop(conn, ws, T.assertions.c.id == e["assertion_id"])
            knowledge.resume(conn, ws, e["replaced"])
            recompute_objects(conn, ws, {obj.id}, None, f"undone by {actor}")
        elif e["op"] == "add_link":
            link_history.changing_ids(conn, [e["link_id"]])
            conn.execute(T.links.update().where(T.links.c.workspace_id == ws, T.links.c.id == e["link_id"]).values(
                status="removed", updated_at=T.now()))
        elif e["op"] == "merge_objects":
            try:
                G.undo_merge(conn, ws, e["merge_id"])
            except (LookupError, ValueError) as exc:
                raise ActionError(str(exc), 409) from exc
        elif e["op"] == "create_object":
            from . import creation  # it builds on this module
            creation.undo(conn, ws, e, actor)


# --------------------------------------------------------------------------- agent proposals
PROPOSAL_NEEDS = {"set_property": ("object_id", "property", "value"), "merge_objects": ("object_id", "related_object_id"),
                  "add_link": ("object_id", "related_object_id")}


def check_proposal(conn: Connection, ws: str, p: dict, view: View) -> None:
    """Refuse a proposal that could never be applied, while the agent can still correct it."""
    missing = [k for k in PROPOSAL_NEEDS.get(p["change"], ()) if p.get(k) in (None, "")]
    if missing:
        raise ActionError(f"A {p['change']} proposal needs {', '.join(missing)}")
    if p["change"] not in PROPOSAL_NEEDS:
        return
    obj = _object(conn, ws, p["object_id"])
    if p["change"] == "set_property":
        _check_property(conn, obj.object_type_id, p["property"])
        if view.hides(obj.object_type_id, p["property"]):
            raise ActionError(f"{p['property']} is hidden from you, so you cannot propose a change to it", 403)
        return
    other = _object(conn, ws, p["related_object_id"])
    if other.id == obj.id:
        raise ActionError("The two objects must be different")
    if p["change"] == "merge_objects" and other.object_type_id != obj.object_type_id:
        raise ActionError("Only objects of the same type can be merged")


def apply_proposal(conn: Connection, ws: str, task: dict, user: dict) -> dict:
    """Carry out an approved agent proposal. Free-form proposals are recorded, not applied."""
    p = task["payload"]
    if p["change"] not in PROPOSAL_NEEDS:
        return {"applied": False, "reason": "This kind of proposal is advice: make the change yourself in the app"}
    check_proposal(conn, ws, p, EVERYTHING)  # the caller checked what the approver may see
    note = f"Proposed by {p.get('proposed_by', 'an agent')}: {p.get('rationale', '')}"[:500]
    if p["change"] == "set_property":
        effect = set_property(conn, ws, p["object_id"], p["property"], p["value"], user["email"], note)
    elif p["change"] == "merge_objects":
        effect = merge(conn, ws, p["object_id"], p["related_object_id"], user["id"], task["id"])
    else:
        effect = add_link(conn, ws, p["object_id"], p["related_object_id"], str(p.get("link_name") or "related to")[:120],
                          user["email"])
    rid = record_edit(conn, ws, p["object_id"], effect, user, note, task=task,
                      submitted_by=str(p.get("proposed_by") or "agent"))
    return {"applied": True, "run_id": rid}


def record_edit(conn: Connection, ws: str, object_id: str, effect: dict, user: dict, note: str = "",
                task: dict | None = None, submitted_by: str | None = None) -> str:
    """Store a one-off edit in the same history as configured actions, so it can be undone the same way."""
    rid = T.new_id("run")
    shown = {k: effect[k] for k in ("property", "value", "name", "target_id", "merged") if k in effect}
    conn.execute(T.action_runs.insert().values(
        id=rid, workspace_id=ws, action_type_id=None, action_name=effect["op"], action_version=1, object_id=object_id,
        parameters=jsonable(shown), status="applied", submitted_by=(submitted_by or user["email"])[:320],
        submitted_by_id=None if task else user["id"], via="agent" if task else "app", decided_by=user["id"],
        review_task_id=task["id"] if task else None, effects=jsonable([effect]), note=note,
        created_at=task["created_at"] if task else T.now(), decided_at=T.now()))
    W.run_changed(conn, ws, rid, "action.applied")
    return rid


# --------------------------------------------------------------------------- action types
MANY_KEY = "many:"  # how the idempotency key of a run starts that is one of several, see ``many``
MAX_LINKED = 200  # linked records one edit may change, so a person can still review the list
Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")]
PropName = Annotated[str, Field(min_length=1, max_length=120)]
_NEW_PROPERTY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")
Scalar = str | bool | int | float


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Parameter(_Strict):
    name: Name
    label: str = Field(default="", max_length=120)
    type: Literal["text", "number", "date", "boolean", "choice", "object"] = "text"
    required: bool = True
    choices: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(default_factory=list, max_length=50)
    object_type_id: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def _choices(self) -> Parameter:
        if (self.type == "choice") != bool(self.choices):
            raise ValueError("choices are required for a choice parameter, and only allowed there")
        return self


class _Comparison(_Strict):
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "is_set", "is_empty"]
    value: Scalar | list[Scalar] | None = None

    @model_validator(mode="after")
    def _right_side(self) -> _Comparison:
        if self.op in ("in", "not_in") and not isinstance(self.value, list):
            raise ValueError(f"{self.op} needs a list of values")
        if self.op in ("eq", "ne", "gt", "gte", "lt", "lte") and (self.value is None or isinstance(self.value, list)):
            raise ValueError(f"{self.op} needs one value")
        return self


class LookupInput(_Strict):
    """What one input of a saved query is filled with. Left blank, the query uses the value it starts with."""
    name: str = Field(min_length=1, max_length=40)
    parameter: Name | None = None
    property: PropName | None = None  # of the object
    value: Scalar | None = None
    special: Literal["object_id", "today"] | None = None

    @model_validator(mode="after")
    def _one_source(self) -> LookupInput:
        if sum(x is not None for x in (self.parameter, self.property, self.value, self.special)) != 1:
            raise ValueError("an input takes exactly one of parameter, property, value or special")
        return self


class Lookup(_Strict):
    """One value that a saved query works out when the action runs, for checks and edits. See ``lookups``."""
    name: Name
    label: str = Field(default="", max_length=120)
    query: str = Field(max_length=40)  # the id of the saved query
    type: Literal["number", "text", "date"] = "number"
    inputs: list[LookupInput] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _once(self) -> Lookup:
        if len({i.name for i in self.inputs}) != len(self.inputs):
            raise ValueError("an input of a saved query can be filled in once")
        return self


class Check(_Comparison):
    """Passes when ``<property, parameter or lookup> <op> <value>`` holds; otherwise ``message`` is shown."""
    property: PropName | None = None
    parameter: Name | None = None
    lookup: Name | None = None
    message: str = Field(min_length=3, max_length=300)

    @model_validator(mode="after")
    def _one_subject(self) -> Check:
        if sum(x is not None for x in (self.property, self.parameter, self.lookup)) != 1:
            raise ValueError("a check reads exactly one property, one parameter or one lookup")
        return self


class Only(_Comparison):
    property: PropName


class _Sets(_Strict):
    """Set ``property`` from exactly one of a parameter, a lookup, a constant, today's date or the submitter."""
    property: PropName
    parameter: Name | None = None
    lookup: Name | None = None
    value: Scalar | None = None
    special: Literal["today", "submitted_by"] | None = None

    @model_validator(mode="after")
    def _one_source(self) -> _Sets:
        if sum(x is not None for x in (self.parameter, self.lookup, self.value, self.special)) != 1:
            raise ValueError("an edit takes exactly one of parameter, lookup, value or special")
        return self

    @property
    def source(self) -> str | None:
        """The input or lookup it takes its value from. When that is blank, nothing is set."""
        return self.parameter or self.lookup


class SetEdit(_Sets):
    op: Literal["set_property"]


class Step(_Strict):
    """A second link to follow, from the records that the first one reaches."""
    link_type_id: str = Field(max_length=40)
    direction: Literal["out", "in"] | None = None  # "out" when the record in between is the link's source
    from_type_id: str | None = Field(default=None, max_length=40)  # of the records in between, filled in on saving


class LinkedEdit(_Sets):
    """Set ``property`` on every record linked to the object, or only on those where ``only_if`` holds.

    With ``then``, the records changed are the ones linked to those, one link further away."""
    op: Literal["set_linked"]
    link_type_id: str = Field(max_length=40)
    direction: Literal["out", "in"] | None = None  # "out" when the action's object is the link's source
    object_type_id: str | None = Field(default=None, max_length=40)  # of the records it changes, filled in on saving
    then: Step | None = None
    only_if: Only | None = None


class LinkEdit(_Strict):
    op: Literal["add_link"]
    name: str = Field(min_length=1, max_length=100)
    parameter: Name


class CreateEdit(_Strict):
    """Create a record that is linked to the object. The type and the link are stored ones, or new names."""
    op: Literal["create_object"]
    object_type_id: str | None = Field(default=None, max_length=40)
    new_type: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9 ]{1,58}[A-Za-z0-9]$")
    link_type_id: str | None = Field(default=None, max_length=40)
    link_name: str | None = Field(default=None, min_length=1, max_length=100)
    direction: Literal["out", "in"] | None = None  # "out" when the action's object is the link's source
    key: Name | None = None  # the parameter that identifies the record; DataGram numbers it when blank
    values: list[_Sets] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _one_of_each(self) -> CreateEdit:
        if (self.object_type_id is None) == (self.new_type is None):
            raise ValueError("a record to create needs exactly one of object_type_id or new_type")
        if self.link_type_id and self.link_name:
            raise ValueError("a record to create takes link_type_id or link_name, not both")
        if len({v.property for v in self.values}) != len(self.values):
            raise ValueError("each property of a new record can be set once")
        return self


class ActionDefinition(_Strict):
    name: Name
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=1000)
    object_type_id: str = Field(max_length=40)
    parameters: list[Parameter] = Field(default_factory=list, max_length=20)
    lookups: list[Lookup] = Field(default_factory=list, max_length=3)
    checks: list[Check] = Field(default_factory=list, max_length=20)
    edits: list[Annotated[SetEdit | LinkedEdit | LinkEdit | CreateEdit, Field(discriminator="op")]] = Field(min_length=1, max_length=20)
    required_role: Literal["editor", "owner"] = "editor"
    requires_approval: bool = True

    @model_validator(mode="after")
    def _references(self) -> ActionDefinition:
        params = {p.name: p for p in self.parameters}
        if len(params) != len(self.parameters):
            raise ValueError("parameter names must be unique")
        for c in self.checks:
            if c.parameter and c.parameter not in params:
                raise ValueError(f"check reads unknown parameter {c.parameter!r}")
        uses = [v for e in self.edits for v in (e.values if isinstance(e, CreateEdit) else [e])]
        found = {k.name for k in self.lookups}
        if len(found) != len(self.lookups) or found & params.keys():
            raise ValueError("each lookup needs a name of its own")
        wanted = {c.lookup for c in self.checks} | self.set_from_lookups()
        if unknown := wanted - found - {None}:
            raise ValueError(f"unknown lookup {min(filter(None, unknown))!r}")
        if unused := found - wanted:
            raise ValueError(f"nothing uses the lookup {min(unused)!r}")
        for i in (i for k in self.lookups for i in k.inputs if i.parameter):
            if i.parameter not in params:
                raise ValueError(f"a lookup reads unknown parameter {i.parameter!r}")
        for u in uses:
            if u.parameter and u.parameter not in params:
                raise ValueError(f"edit reads unknown parameter {u.parameter!r}")
            if isinstance(u, LinkEdit) and params[u.parameter].type != "object":
                raise ValueError("add_link needs an object parameter")
            if isinstance(u, _Sets) and u.parameter and params[u.parameter].type == "object":
                raise ValueError("an object parameter can only be used by add_link")
        for e in self.edits:
            if isinstance(e, CreateEdit) and e.key and (e.key not in params or params[e.key].type not in ("text", "number")):
                raise ValueError("the key of a new record must be a text or number parameter")
        targets = [(*(x for s in _steps(e) for x in (s.link_type_id, s.direction)), e.property) if isinstance(e, LinkedEdit)
                   else (e.property,) for e in self.edits if isinstance(e, _Sets)]
        if len(set(targets)) != len(targets):
            raise ValueError("an action can set each property once")
        return self

    def set_from_lookups(self) -> set[str]:
        """The lookups whose value is written somewhere, and not only checked."""
        return {v.lookup for e in self.edits for v in (e.values if isinstance(e, CreateEdit) else [e])
                if isinstance(v, _Sets) and v.lookup}


def _steps(e: LinkedEdit) -> list[LinkedEdit | Step]:
    """The links that ``e`` follows, in order."""
    return [e, e.then] if e.then else [e]


def _stored(d: ActionDefinition) -> dict:
    """``d`` as it is saved. ``then`` and lookups are left out where not used, so an older version can still read those."""
    out = d.model_dump(mode="json")
    if not out["lookups"]:
        del out["lookups"]
    for e in (*out["checks"], *out["edits"], *(v for e in out["edits"] for v in e.get("values", ()))):
        for name in ("then", "lookup"):
            if e.get(name, 0) is None:
                del e[name]
    return out


_KINDS = {"number": "decimal", "date": "date", "boolean": "boolean"}


def save_action_type(conn: Connection, ws: str, d: ActionDefinition, user: dict) -> str:
    """Create an action type, or a new version of the one with the same name."""
    about, own, left_out = per_type(conn, ws, d)
    from . import creation  # it builds on this module
    d = d.model_copy(update={"edits": [
        _shared(about, e) if isinstance(e, LinkedEdit) and about.is_interface else
        _resolve(conn, ws, about.id, about.name, e) if isinstance(e, LinkedEdit) else
        creation.resolve(conn, ws, about, d, e, user) if isinstance(e, CreateEdit) else e for e in d.edits]})
    try:  # with the directions filled in, two edits can turn out to be the same one
        ActionDefinition.model_validate(d.model_dump(mode="json"))
    except ValueError as exc:
        raise ActionError("An action can set each property of the linked records once") from exc
    for p in d.parameters:
        if p.object_type_id and _types_of(conn, ws, p.object_type_id) is None:
            raise ActionError(f"Parameter {p.name!r} names an unknown object type")
    known = {p["name"] for p in about.properties}
    for c in d.checks:
        if c.property and c.property not in known:
            raise ActionError(f"A check reads {c.property!r}, which is not a property of {about.name}")
    if d.lookups:
        from . import lookups  # it builds on this module
        lookups.check(conn, ws, d, about)
    if about.is_interface:
        for e in d.edits:
            if isinstance(e, SetEdit) and e.property not in known:
                raise ActionError(f"{e.property!r} is not a property of {about.name}. Add it to the interface first")
        if not own:
            raise ActionError(f"No type of {about.name} can use this action: {next(iter(left_out.values()))}")
    else:
        add_properties(conn, ws, d.object_type_id, d.name, [e for e in d.edits if isinstance(e, SetEdit)], [*d.parameters, *d.lookups], user)
    old = conn.execute(sa.select(T.action_types).where(T.action_types.c.workspace_id == ws,
                                                       T.action_types.c.name == d.name)).first()
    # The column must name a real object type. For an interface it holds one of its types; the definition decides.
    values = {"title": d.title, "object_type_id": next(iter(own)), "definition": _stored(d),
              "status": "active", "updated_at": T.now()}
    if old:
        conn.execute(T.action_types.update().where(T.action_types.c.id == old.id).values(
            version=old.version + 1, **values))
        aid = old.id
    else:
        aid = T.new_id("act")
        conn.execute(T.action_types.insert().values(id=aid, workspace_id=ws, name=d.name, version=1,
                                                    created_by=user["id"], created_at=T.now(), **values))
    _record_ontology_change(conn, ws, {"op": "update_action_type" if old else "create_action_type", "type": about.name,
                                       "name": d.name}, actor=user["email"])
    return aid


def _shared(about: Target, e: LinkedEdit) -> LinkedEdit:
    """``e`` as an interface keeps it: its link is a shared one, so each type fills in the rest for itself."""
    if e.link_type_id not in about.link_names:
        raise ActionError(f"{e.link_type_id!r} is not a shared link of {about.name}. Add it to the interface first")
    return e.model_copy(update={"direction": None, "object_type_id": None,
                                "then": e.then and e.then.model_copy(update={"from_type_id": None})})


def _resolve(conn: Connection, ws: str, type_id: str, name: str, e: LinkedEdit) -> LinkedEdit:
    """``e`` with the direction and the type of the linked records filled in, once it is known to work."""
    direction, other = _follow(conn, ws, type_id, name, e)
    then = e.then
    if then:
        between = other
        way, other = _follow(conn, ws, between, G._type_map(conn, ws)[between]["name"], then)
        then = then.model_copy(update={"direction": way, "from_type_id": between})
    _check_property(conn, other, e.property)
    if e.only_if and e.only_if.property not in {p["name"] for p in G._type_map(conn, ws)[other]["properties"]}:
        raise ActionError(f"{e.only_if.property!r} is not a property of {G._type_map(conn, ws)[other]['name']}")
    return e.model_copy(update={"direction": direction, "object_type_id": other, "then": then})


def _follow(conn: Connection, ws: str, type_id: str, name: str, step: LinkedEdit | Step) -> tuple[str, str]:
    """The direction of ``step`` from an object of ``type_id``, and the type it leads to."""
    lt = G._link_type_map(conn, ws).get(step.link_type_id)
    if lt is None or lt["status"] == "rejected" or type_id not in (lt["source_type_id"], lt["target_type_id"]):
        raise ActionError(f"{name} has no such link")
    source, target = lt["source_type_id"], lt["target_type_id"]
    if source == target and step.direction is None:
        raise ActionError(f"“{lt['name']}” joins two of the same type, so say the direction: out or in")
    direction = step.direction or ("out" if source == type_id else "in")
    mine, other = (source, target) if direction == "out" else (target, source)
    if mine != type_id:
        raise ActionError(f"“{lt['name']}” does not run in that direction from {name}")
    return direction, other


def add_properties(conn: Connection, ws: str, type_id: str, action: str, sets: Sequence[_Sets],
                   parameters: Sequence[Parameter | Lookup], user: dict) -> None:
    """Add the properties that an action sets for the first time on one object type."""
    t = G._type_map(conn, ws)[type_id]
    params = {p.name: p for p in parameters}
    known = {p["name"] for p in t["properties"]}
    new = []
    for e in sets:
        if e.property == t["key_property"]:
            raise ActionError("An action cannot change the identity key")
        if e.property in (former := current_names(t["properties"])):
            raise ActionError(f"{e.property} of {t['name']} is now called {former[e.property]}")
        if e.property not in known:
            if not _NEW_PROPERTY.fullmatch(e.property):
                raise ActionError(f"{e.property!r} cannot be a new property: use letters, digits and underscores")
            kind = "date" if e.special == "today" else _KINDS.get(params[e.source].type if e.source else "", "text")
            new.append({"name": e.property, "type": kind, "sources": [f"action {action}"]})
    if new:
        conn.execute(T.object_types.update().where(T.object_types.c.id == t["id"]).values(
            properties=jsonable([*t["properties"], *new]), version=t["version"] + 1, updated_at=T.now()))
        _record_ontology_change(conn, ws, {"op": "add_properties", "type": t["name"],
                                           "properties": [p["name"] for p in new]}, actor=user["email"])


# --------------------------------------------------------------------------- one type, or an interface over several
def _own(conn: Connection, ws: str, d: ActionDefinition, about: Target, t: dict) -> ActionDefinition | str:
    """``d`` under the property names of one type, or why that type cannot use it."""
    names = about.maps[t["id"]] or {}
    inputs = [i for k in d.lookups for i in k.inputs]
    wanted = [x.property for x in (*d.checks, *d.edits, *inputs) if isinstance(x, Check | SetEdit | LookupInput) and x.property]
    if missing := next((p for p in wanted if p not in names), None):
        return f"{t['name']} does not say which property is its {missing}"
    sets = [names[e.property] for e in d.edits if isinstance(e, SetEdit) and e.property in names]
    if t["key_property"] in sets:
        return f"{t['key_property']} identifies each {t['name']}, so an action cannot change it"
    if len(set(sets)) != len(sets):
        return f"It would set the same property of {t['name']} twice"
    edits: list = []
    seen: list[tuple] = []
    for e in d.edits:
        if isinstance(e, SetEdit):
            e = e.model_copy(update={"property": names[e.property]})
        elif isinstance(e, LinkedEdit):
            if e.link_type_id not in about.link_names:
                return f"{about.name} no longer has a link {e.link_type_id}"
            try:
                e = _on_type(conn, ws, about, t, e)
            except ActionError as exc:
                return str(exc)
            seen.append((*((s.link_type_id, s.direction) for s in _steps(e)), e.property))
        edits.append(e)
    if len(set(seen)) != len(seen):
        return f"It would set the same property of the records linked to {t['name']} twice"
    return d.model_copy(update={
        "object_type_id": t["id"], "edits": edits,
        "lookups": [k.model_copy(update={"inputs": [i.model_copy(update={"property": names[i.property]}) if i.property else i
                                                    for i in k.inputs]}) for k in d.lookups],
        "checks": [c.model_copy(update={"property": names[c.property]}) if c.property else c for c in d.checks]})


def _on_type(conn: Connection, ws: str, about: Target, t: dict, e: LinkedEdit) -> LinkedEdit:
    """``e``, written for an interface, with the link that one of its types has.

    Its properties are looked up under the name they have now: a rename cannot rewrite a definition that is also
    about records of other types."""
    if (own := about.way(t["id"], e.link_type_id)) is None:
        raise ActionError(f"{t['name']} has no {e.link_type_id}")
    e = e.model_copy(update=own._asdict())
    types = G._type_map(conn, ws)
    _, other = _follow(conn, ws, t["id"], t["name"], e)
    if e.then:
        _, other = _follow(conn, ws, other, types[other]["name"], e.then)
    now = current_names(types[other]["properties"])
    only = e.only_if and e.only_if.model_copy(update={"property": now.get(e.only_if.property, e.only_if.property)})
    return _resolve(conn, ws, t["id"], t["name"], e.model_copy(update={
        "property": now.get(e.property, e.property), "only_if": only}))


def per_type(conn: Connection, ws: str, d: ActionDefinition) -> tuple[Target, dict[str, ActionDefinition], dict[str, str]]:
    """What ``d`` changes, its definition for each type it works on, and why any other type is left out."""
    from . import interfaces as I  # it builds on this module
    about = I.target(conn, ws, d.object_type_id)
    if about is None:
        raise ActionError("Object type not found", 404)
    if not about.is_interface:
        return about, {about.id: d}, {}
    if about.problem:
        raise ActionError(f"The interface {about.name} needs fixing first: {about.problem}", 409)
    types = G._type_map(conn, ws)
    found = {tid: _own(conn, ws, d, about, types[tid]) for tid in about.maps}
    return (about, {k: v for k, v in found.items() if isinstance(v, ActionDefinition)},
            {k: v for k, v in found.items() if isinstance(v, str)})


def _for_object(conn: Connection, ws: str, d: ActionDefinition, type_id: str) -> ActionDefinition:
    if d.object_type_id == type_id:
        return d
    if d.object_type_id.startswith("if_"):
        _, own, left_out = per_type(conn, ws, d)
        if type_id in own:
            return own[type_id]
        if type_id in left_out:
            raise ActionError(f"This action cannot be used here: {left_out[type_id]}")
    raise ActionError("This action does not apply to that type of object")


def _types_of(conn: Connection, ws: str, ident: str) -> list[str] | None:
    """The object types that ``ident``, a type or an interface, stands for."""
    from . import interfaces as I
    if ident.startswith("if_"):
        about = I.target(conn, ws, ident)
        return about.type_ids if about else None
    return [ident] if ident in G._type_map(conn, ws) else None


def _shown_edits(d: ActionDefinition) -> list[dict]:
    return [e.model_dump(mode="json", exclude_none=True) for e in d.edits]


def _reads(d: ActionDefinition) -> list[list[str]]:
    """Every [type, property] that ``d``, written for one type, reads or sets. A run keeps this list, so later
    versions of the action cannot change who may see the run."""
    pairs = {(d.object_type_id, x.property) for x in (*d.checks, *d.edits, *(i for k in d.lookups for i in k.inputs))
             if isinstance(x, Check | SetEdit | LookupInput) and x.property}
    for e in d.edits:
        if isinstance(e, LinkedEdit):
            pairs |= {(e.object_type_id or "", p) for p in (e.property, e.only_if and e.only_if.property) if p}
        if isinstance(e, CreateEdit):
            pairs |= {(e.object_type_id or "", v.property) for v in e.values}
    return [list(p) for p in sorted(pairs)]


def list_action_types(conn: Connection, ws: str, view: View, object_type_id: str | None = None) -> list[dict]:
    """Every action this reader may see, with ``applies_to``: the types it works on, and ``left_out``: why others
    are not among them. A definition holds values, so one that uses a hidden property is left out."""
    types, links = G._type_map(conn, ws), G._link_type_map(conn, ws)
    out = []
    for r in conn.execute(sa.select(T.action_types).where(
            T.action_types.c.workspace_id == ws, T.action_types.c.status == "active").order_by(T.action_types.c.title)):
        ident, problem, left = r.definition["object_type_id"], None, {}
        name, on = types.get(ident, {}).get("name"), [ident]
        own: dict[str, ActionDefinition] = {}
        if ident.startswith("if_"):
            try:
                about, own, left = per_type(conn, ws, ActionDefinition.model_validate(r.definition))
                name, on = about.name, list(own)
            except ActionError as exc:
                name, on, problem = None, [], str(exc)
        if view:
            if not ident.startswith("if_"):
                own = {ident: ActionDefinition.model_validate(r.definition)}
            on = [t for t in on if t in own and view.allows_run(t, {}, own[t].model_dump(mode="json"))]
            if not on:
                continue
        if object_type_id and object_type_id not in on:
            continue
        out.append({**r.definition, "id": r.id, "version": r.version, "object_type": name, "applies_to": on,
                    "applies_to_names": [types[t]["name"] for t in on if t in types],
                    "left_out": list(left.values()), "problem": problem,
                    "also_changes": _also_changes(
                        [own[t].model_dump(mode="json") for t in ([object_type_id] if object_type_id else on)]
                        if ident.startswith("if_") else [r.definition], types, links),
                    "creates": [{"type": types.get(e["object_type_id"], {}).get("name"),
                                 "link": links.get(e["link_type_id"], {}).get("name"),
                                 "properties": [v["property"] for v in e["values"]]}
                                for e in r.definition["edits"] if e["op"] == "create_object"]})
    return out


def _also_changes(definitions: list[dict], types: dict[str, dict], links: dict[str, dict]) -> list[dict]:
    """What each linked edit changes. An interface has one definition for each of its types, and each is listed once."""
    out: list[dict] = []
    for e in (e for d in definitions for e in d["edits"] if e["op"] == "set_linked"):
        one = {"type": types.get(e["object_type_id"], {}).get("name"), "property": e["property"],
               "link": links.get(e["link_type_id"], {}).get("name"),
               "then": {"type": types.get(e["then"]["from_type_id"], {}).get("name"),  # what the second link starts from
                        "link": links.get(e["then"]["link_type_id"], {}).get("name")} if e.get("then") else None}
        if one not in out:
            out.append(one)
    return out


def parameter_schema(d: dict) -> dict:
    """The definition's parameters as JSON Schema, for agents and generated forms."""
    kinds = {"number": {"type": "number"}, "boolean": {"type": "boolean"}, "date": {"type": "string", "format": "date"}}
    props = {}
    for p in d["parameters"]:
        spec = dict(kinds.get(p["type"], {"type": "string"}))
        if p["type"] == "choice":
            spec["enum"] = p["choices"]
        spec["description"] = p["label"] or p["name"].replace("_", " ")
        if p["type"] == "object":
            spec["description"] += " (an object ID)"
        props[p["name"]] = spec
    return {"type": "object", "properties": props, "required": [p["name"] for p in d["parameters"] if p["required"]],
            "additionalProperties": False}


def _clean_parameters(conn: Connection, ws: str, d: ActionDefinition, given: dict) -> dict:
    unknown = set(given) - {p.name for p in d.parameters}
    if unknown:
        raise ActionError(f"Unknown inputs: {', '.join(sorted(map(str, unknown)))}")
    out: dict[str, Any] = {}
    for p in d.parameters:
        v = given.get(p.name)
        label = p.label or p.name
        if v is None or v == "":
            if p.required:
                raise ActionError(f"{label} is required")
            continue
        if p.type == "boolean":
            if not isinstance(v, bool):
                raise ActionError(f"{label} must be true or false")
        elif p.type == "number":
            number = None if isinstance(v, bool) else _number(v)
            if number is None:
                raise ActionError(f"{label} must be a number")
            v = _plain(number)
        elif not isinstance(v, str) or len(v) > 2000:
            raise ActionError(f"{label} must be text of at most 2,000 characters")
        elif p.type == "date":
            try:
                v = date.fromisoformat(v).isoformat()
            except ValueError as exc:
                raise ActionError(f"{label} must be a date such as 2026-12-31") from exc
        elif p.type == "choice" and v not in p.choices:
            raise ActionError(f"{label} must be one of: {', '.join(p.choices)}")
        elif p.type == "object":
            other = _object(conn, ws, v)
            if p.object_type_id and other.object_type_id not in (_types_of(conn, ws, p.object_type_id) or ()):
                raise ActionError(f"{label} is the wrong type of object")
        out[p.name] = v
    return out


def _number(v: Any) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        n = Decimal(str(v).replace(",", "").strip())
    except InvalidOperation:
        return None
    return n if n.is_finite() and abs(n.adjusted()) < 30 else None


def _plain(n: Decimal) -> int | float | str:
    """As JSON stores imported numbers; text only when a float would lose digits."""
    if n == n.to_integral_value():
        return int(n)
    return float(n) if Decimal(repr(float(n))) == n else format(n, "f")


WIDE = Context(prec=100)  # digits enough for every number that ``_number`` takes; the usual 28 are not


def _rounded(n: Decimal, to: str) -> Decimal:
    return n.quantize(Decimal(to), context=WIDE)


_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


def compare(left: Any, op: str, right: Any) -> bool:
    """Compare as numbers when both sides are numbers, else as text (ISO dates sort correctly)."""
    if op in ("is_set", "is_empty"):
        return (left not in (None, "")) == (op == "is_set")
    if op in ("in", "not_in"):
        return any(compare(left, "eq", x) for x in right) == (op == "in")
    if left in (None, ""):
        return op == "ne"
    a, b = _number(left), _number(right)
    if a is None or b is None:
        if op in ("gt", "gte", "lt", "lte") and not (_ISO.match(str(left)) and _ISO.match(str(right))):
            return False  # "abc" > 5 has no answer, so the check does not pass
        a, b = str(left).casefold(), str(right).casefold()  # type: ignore[assignment]
    return {"eq": a == b, "ne": a != b, "gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]


def _run_checks(d: ActionDefinition, obj, given: dict) -> None:
    """``given`` holds the inputs and what the lookups found."""
    for c in d.checks:
        left = (obj.properties or {}).get(c.property) if c.property else given.get(c.parameter or c.lookup or "")
        if not compare(left, c.op, c.value):
            raise ActionError(c.message, 409)


def _reached(ws: str, e: LinkedEdit, object_id: str) -> sa.Select:
    """The ids of the records that the links of ``e`` lead to from the object, which is never one of them."""
    froms: Any = None
    at: Any = object_id
    where, order = [], []
    for step in _steps(e):
        t = T.links.alias()
        mine, far = (t.c.source_id, t.c.target_id) if step.direction == "out" else (t.c.target_id, t.c.source_id)
        froms = t if froms is None else froms.join(t, mine == at)
        where += [t.c.workspace_id == ws, t.c.link_type_id == step.link_type_id, t.c.status == "active", far != object_id]
        if at is object_id:
            where.append(mine == object_id)
        else:  # a record in between that is no longer there leads nowhere
            where.append(at.in_(sa.select(T.objects.c.id).where(T.objects.c.workspace_id == ws, T.objects.c.status == "active")))
        at = far
        order.append(t.c.id)
    return sa.select(at).select_from(froms).where(*where).order_by(*order)


def _linked(conn: Connection, ws: str, d: ActionDefinition, object_id: str, given: Collection[str],
            lock: bool = True) -> list[list]:
    """For each linked edit, the records it would change now. None for one whose optional input is not in ``given``.

    The links are locked with the records, so nobody can take a record off the list before the change is saved.
    The object was locked before them, so two runs that point at each other can deadlock. PostgreSQL then stops one."""
    out: list[list] = []
    o = T.objects.c
    try:
        # A savepoint, so the caller can still record the refusal after a deadlock.
        with conn.begin_nested() if lock and conn.dialect.name == "postgresql" else nullcontext():
            for e in d.edits:
                if not isinstance(e, LinkedEdit):
                    continue
                if e.parameter and e.parameter not in given:
                    out.append([])
                    continue
                q = _reached(ws, e, object_id)
                ids = sorted(set(conn.execute(q.with_for_update(read=True) if lock else q).scalars()))
                rows: list = []
                for i in range(0, len(ids), 500):
                    q = sa.select(T.objects).where(o.workspace_id == ws, o.status == "active", o.id.in_(ids[i:i + 500]),
                                                   o.object_type_id == e.object_type_id).order_by(o.id)
                    rows += conn.execute(q.with_for_update() if lock else q).all()
                c = e.only_if
                rows = [r for r in rows if c is None or compare((r.properties or {}).get(c.property), c.op, c.value)]
                if len(rows) > MAX_LINKED:
                    raise LinkedError(f"This would change {len(rows):,} linked records. One action can change {MAX_LINKED}", 409)
                out.append(rows)
    except sa.exc.OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) != "40P01":
            raise
        raise LinkedError("Someone else was changing the same records at that moment. Try again", 409) from exc
    return out


def _ids(linked: list[list]) -> list[list[str]]:
    return [[r.id for r in rows] for rows in linked]


def linked_records(conn: Connection, ws: str, name: str, object_id: str, view: View,
                   given: Collection[str] = ()) -> list[dict]:
    """The linked records that running the action on this object would change, for the person about to run it.

    ``given`` names the optional inputs they filled in."""
    row = conn.execute(sa.select(T.action_types.c.definition).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.name == name, T.action_types.c.status == "active")).first()
    if row is None:
        raise ActionError(f"There is no action named {name!r}", 404)
    obj = _object(conn, ws, object_id)
    d = _for_object(conn, ws, ActionDefinition.model_validate(row.definition), obj.object_type_id)
    if not view.allows_run(obj.object_type_id, {}, d.model_dump(mode="json")):
        raise ActionError("This action uses a property that is hidden from you", 403)
    types = G._type_map(conn, ws)
    edits = [e for e in d.edits if isinstance(e, LinkedEdit)]
    inputs = {p.name for p in d.parameters if p.required} | set(given)
    return [{"property": e.property, "type": types[e.object_type_id or ""]["name"],
             "records": [{"id": r.id, "title": r.title} for r in rows]}
            for e, rows in zip(edits, _linked(conn, ws, d, obj.id, inputs, lock=False), strict=True)]


def _lookups(conn: Connection, ws: str, d: ActionDefinition, obj, params: dict,
             seen: dict | None = None) -> tuple[dict, dict, list[list[str]]]:
    """The inputs with what the lookups found, the found values that are written, and the properties behind them.

    With ``seen``, the values that a person was shown, anything else is refused: nobody agrees to a value they did not see."""
    if not d.lookups:
        return params, {}, []
    from . import lookups  # it builds on this module
    found, reads = lookups.work_out(conn, ws, d, obj, params)
    written = {k: found.get(k) for k in sorted(d.set_from_lookups())}
    if seen is not None and jsonable(written) != seen:
        raise ActionError("What the saved query works out is not the same any more. Look at the new value and send it again", 409)
    return {**params, **found}, written, reads


def _one_at_a_time(conn: Connection, action_type_id: str, d: ActionDefinition) -> None:
    """Runs of an action with a lookup wait for each other. Otherwise two at once could both pass a check on a total
    that each of them changes. Before any object is locked."""
    if d.lookups:
        a = T.action_types.c
        conn.execute(sa.select(a.id).where(a.id == action_type_id).with_for_update(key_share=True)).all()


def _apply(conn: Connection, ws: str, d: ActionDefinition, obj, given: dict, submitted_by: str, actor: str,
           note: str, linked: list[list], reads: list[list[str]]) -> list[dict]:
    effects = []
    left = iter(linked)

    def value_of(e: _Sets) -> Any:
        if e.source:
            return given[e.source]
        if e.special:
            return T.now().date().isoformat() if e.special == "today" else submitted_by
        return e.value
    now: dict[tuple[str, str], Any] = {}  # set by this run already: two links can lead to the same record
    for e in d.edits:
        rows = next(left) if isinstance(e, LinkedEdit) else []
        if isinstance(e, LinkEdit):
            if e.parameter in given:
                effects.append(add_link(conn, ws, obj.id, given[e.parameter], e.name, actor))
            continue
        why = f"{d.title}: {obj.title}. {note}".strip()[:500]
        if isinstance(e, CreateEdit):
            from . import creation  # it builds on this module
            effects.append(creation.create(
                conn, ws, e, obj.id, given.get(e.key or ""),
                {v.property: value_of(v) for v in e.values if not v.source or v.source in given}, actor, why))
            continue
        if e.source and e.source not in given:
            continue  # an optional input left blank changes nothing
        value = value_of(e)
        if isinstance(e, SetEdit):
            effects.append(set_property(conn, ws, obj.id, e.property, value, actor, note))
            continue
        for r in rows:
            if now.get((r.id, e.property), (r.properties or {}).get(e.property)) != jsonable(value):
                effects.append({**set_property(conn, ws, r.id, e.property, value, actor, why), "object_type_id": r.object_type_id})
                now[r.id, e.property] = jsonable(value)
    if not effects:
        raise ActionError("Nothing to change: the inputs are blank, or no linked record needs it", 409 if linked else 422)
    effects[0]["reads"] = [*_reads(d), *reads]
    return effects


def submit(conn: Connection, ws: str, name: str, object_id: str, parameters: dict, *, submitted_by: str,
           user: dict | None, role: str | None, view: View, note: str = "",
           idempotency_key: str | None = None, via: str = "agent", rule: dict | None = None,
           expected: list[list[str]] | None = None, worked_out: dict | None = None, task: str | None = None) -> dict:
    """Submit an action. ``user`` is None for an agent or a rule (``via``), whose run always waits for approval.

    ``rule`` is the ``rule_id`` that asks and the properties it ``reads``; two rules never share a request.
    ``expected`` is the linked records the person was shown, and ``worked_out`` the values of lookups; if they are not
    the same any more, nothing is done.
    ``task`` is the request for approval that this run is one part of. The caller writes it."""
    via = "app" if user else via
    row = conn.execute(sa.select(T.action_types).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.name == name,
        T.action_types.c.status == "active")).first()
    if row is None:
        raise ActionError(f"There is no action named {name!r}", 404)
    d = ActionDefinition.model_validate(row.definition)
    if user and ROLES[role or "viewer"] < ROLES[d.required_role]:
        raise ActionError(f"This action needs the {d.required_role} role", 403)
    from . import creation  # it builds on this module
    creation.lock_types(conn, d)
    _one_at_a_time(conn, row.id, d)
    obj = _object(conn, ws, object_id)
    d = _for_object(conn, ws, d, obj.object_type_id)
    if not view.allows_run(obj.object_type_id, {}, d.model_dump(mode="json")):
        raise ActionError("This action uses a property that is hidden from you", 403)
    params = _clean_parameters(conn, ws, d, parameters)
    same = [T.action_runs.c.workspace_id == ws]
    if idempotency_key:
        same.append(T.action_runs.c.idempotency_key == idempotency_key)
    else:  # an agent that repeats itself gets its waiting request back, not a second one
        same += [T.action_runs.c.via == via, T.action_runs.c.status == "waiting", T.action_runs.c.action_name == name,
                 T.action_runs.c.object_id == object_id, T.action_runs.c.submitted_by == submitted_by]
    if idempotency_key or user is None:
        for seen in conn.execute(sa.select(T.action_runs, T.review_tasks.c.payload).select_from(T.action_runs.outerjoin(
                T.review_tasks, T.review_tasks.c.id == T.action_runs.c.review_task_id)).where(*same)).mappings():
            if rule and (seen["payload"] or {}).get("rule_id") != rule["rule_id"]:
                continue
            if (seen["action_name"], seen["object_id"], seen["parameters"]) == (name, object_id, jsonable(params)):
                # The action may have been redefined since, so what counts is what the saved run used.
                if not view.allows_run(obj.object_type_id, {**seen, **{k: (seen["payload"] or {}).get(k) for k in (
                        "reads", "edits")}}, None):
                    if idempotency_key:
                        raise ActionError("That request used a property that is hidden from you", 403)
                    continue
                return run_view(seen, repeated=True)
            if idempotency_key:
                raise ActionError("This idempotency key was already used for a different request", 409)
    given, written, reads = _lookups(conn, ws, d, obj, params, worked_out)
    _run_checks(d, obj, given)
    linked = _linked(conn, ws, d, obj.id, params)
    if expected is not None and _ids(linked) != expected:
        raise ActionError("The linked records are not the ones you were shown. Check the new list and send it again", 409)
    creation.check(conn, ws, d, params, obj.id)
    waits = user is None or d.requires_approval
    rid = T.new_id("run")
    effects = [] if waits else _apply(conn, ws, d, obj, given, submitted_by, submitted_by, note, linked, reads)
    task_id = task if waits else None
    if waits and not task:
        task_id = T.new_id("rv")
        conn.execute(T.review_tasks.insert().values(
            id=task_id, workspace_id=ws, kind="action_run", status="open", title=f"{d.title}: {obj.title}"[:400],
            fingerprint=f"action:{rid}", created_at=T.now(), payload=jsonable({
                "run_id": rid, "action": d.name, "title": d.title, "object_id": obj.id, "parameters": params,
                "edits": _shown_edits(d), "submitted_by": submitted_by, "linked": _ids(linked), "creates": creation.names(conn, ws, d),
                "via": via, "note": note, **({"worked_out": written, "labels": {k.name: k.label or k.name for k in d.lookups}} if written else {}),
                **(rule or {}), "reads": [*(rule or {}).get("reads", []), *_reads(d), *reads]})))
    values = {"id": rid, "workspace_id": ws, "action_type_id": row.id, "action_name": d.name, "action_version": row.version,
              "object_id": obj.id, "parameters": jsonable(params), "status": "waiting" if waits else "applied",
              "submitted_by": submitted_by[:320], "submitted_by_id": user["id"] if user else None,
              "via": via, "decided_by": None, "review_task_id": task_id,
              "effects": jsonable(effects), "note": note, "idempotency_key": idempotency_key,
              "created_at": T.now(), "decided_at": None if waits else T.now()}
    conn.execute(T.action_runs.insert().values(**values))
    if not waits:
        W.run_changed(conn, ws, rid, "action.applied")
    return run_view(values)


def decide(conn: Connection, ws: str, task: dict, approve: bool, user: dict, role: str) -> dict:
    """Approve or reject a waiting run. Checks run again, because the graph may have moved on."""
    if "runs" in task["payload"]:
        from . import many  # it builds on this module
        return many.decide(conn, ws, task, approve, user, role)
    run = conn.execute(sa.select(T.action_runs).where(
        T.action_runs.c.workspace_id == ws, T.action_runs.c.id == task["payload"]["run_id"])).mappings().one()
    if not approve:
        conn.execute(T.action_runs.update().where(T.action_runs.c.id == run["id"]).values(
            status="rejected", decided_by=user["id"], decided_at=T.now()))
        return {"applied": False, "run_id": run["id"]}
    row = conn.execute(sa.select(T.action_types).where(T.action_types.c.id == run["action_type_id"])).one()
    if row.version != run["action_version"] or row.status != "active":
        raise ActionError("This action was changed or retired after it was submitted. Reject it and submit it again", 409)
    d = ActionDefinition.model_validate(row.definition)
    if ROLES[role] < ROLES[d.required_role]:
        raise ActionError(f"Approving this action needs the {d.required_role} role", 403)
    if run["submitted_by_id"] == user["id"] and role != "owner":
        raise ActionError("Someone else must approve an action you submitted", 403)
    from . import creation  # it builds on this module
    creation.lock_types(conn, d)
    _one_at_a_time(conn, row.id, d)
    obj = _object(conn, ws, run["object_id"])
    own = _for_object(conn, ws, d, obj.object_type_id)
    if own is not d and _shown_edits(own) != task["payload"].get("edits"):
        raise ActionError("The interface was changed after this was submitted, so it would now change another property. "
                          "Reject it and submit it again", 409)
    d = own
    params = _clean_parameters(conn, ws, d, run["parameters"])
    given, _, reads = _lookups(conn, ws, d, obj, params, task["payload"].get("worked_out", {}))
    _run_checks(d, obj, given)
    linked = _linked(conn, ws, d, obj.id, params)
    if _ids(linked) != task["payload"].get("linked", []):
        raise ActionError("The linked records are not the same ones as when this was submitted. "
                          "Reject it and submit it again", 409)
    note = run["note"]
    if run["via"] == "rule":
        from .automations import still_matches  # it builds on this module
        if not still_matches(conn, ws, task["payload"], obj.id):
            raise ActionError("It no longer matches the rule that asked for it, so it cannot be approved", 409)
        note = ""  # an object's history has no record of what the rule read, so the reason stays on the request
    effects = _apply(conn, ws, d, obj, given, run["submitted_by"], user["email"], note, linked, reads)
    conn.execute(T.action_runs.update().where(T.action_runs.c.id == run["id"]).values(
        status="applied", effects=jsonable(effects), decided_by=user["id"], decided_at=T.now()))
    W.run_changed(conn, ws, run["id"], "action.applied")
    return {"applied": True, "run_id": run["id"]}


def undo_run(conn: Connection, ws: str, run_id: str, user: dict, role: str) -> dict:
    claimed = conn.execute(T.action_runs.update().where(
        T.action_runs.c.workspace_id == ws, T.action_runs.c.id == run_id, T.action_runs.c.status == "applied").values(
        status="undone", undone_at=T.now())).rowcount
    run = conn.execute(sa.select(T.action_runs).where(T.action_runs.c.workspace_id == ws,
                                                      T.action_runs.c.id == run_id)).mappings().first()
    if run is None:
        raise ActionError("Action run not found", 404)
    if not claimed:
        raise ActionError(f"Only an applied action can be undone; this one is {run['status']}", 409)
    if run["action_type_id"]:
        d = conn.execute(sa.select(T.action_types.c.definition).where(
            T.action_types.c.id == run["action_type_id"])).scalar_one()
        if ROLES[role] < ROLES[d["required_role"]]:
            raise ActionError(f"Undoing this action needs the {d['required_role']} role", 403)
    undo_effects(conn, ws, run["effects"], user["email"])
    W.run_changed(conn, ws, run_id, "action.undone")
    return run_view({**run, "status": "undone"})


def run_view(r: Any, repeated: bool = False) -> dict:
    keep = ("id", "action_name", "action_version", "object_id", "parameters", "status", "submitted_by", "via",
            "review_task_id", "effects", "note", "created_at", "decided_at")
    key = r["idempotency_key"] or ""
    return {**{k: r[k] for k in keep}, "repeated": repeated, "together": key.split(":")[1] if key.startswith(MANY_KEY) else None}


def list_runs(conn: Connection, ws: str, view: View, object_id: str | None = None, limit: int = 100) -> list[dict]:
    q = sa.select(T.action_runs, T.objects.c.title.label("object_title"), T.objects.c.object_type_id,
                  T.action_types.c.definition, T.review_tasks.c.payload).select_from(
        T.action_runs.outerjoin(T.objects, T.objects.c.id == T.action_runs.c.object_id)
        .outerjoin(T.action_types, T.action_types.c.id == T.action_runs.c.action_type_id)
        .outerjoin(T.review_tasks, T.review_tasks.c.id == T.action_runs.c.review_task_id)).where(
        T.action_runs.c.workspace_id == ws)
    if object_id:  # the runs on it, and those on another record that changed it too
        q = q.where(sa.or_(T.action_runs.c.object_id == object_id, sa.cast(T.action_runs.c.effects, sa.Text).contains(
            f'"object_id": "{object_id}"', autoescape=True)))
    from . import interfaces as I
    abouts: dict[str, Target | None] = {}
    out = []
    for r in conn.execute(q.order_by(T.action_runs.c.created_at.desc()).limit(limit)).mappings():
        ident = (r["definition"] or {}).get("object_type_id", "")
        if view and ident.startswith("if_") and ident not in abouts:
            abouts[ident] = I.target(conn, ws, ident)
        if view.allows_run(r["object_type_id"], {**r, "reads": (r["payload"] or {}).get("reads")}, r["definition"],
                           abouts.get(ident)):
            out.append({**run_view(r), "object_title": r["object_title"]})
    return out
