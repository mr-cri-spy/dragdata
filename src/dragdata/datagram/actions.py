"""Governed actions: every change a person or an agent makes to the graph runs through here.

Two layers:

* **Edits** (:func:`set_property`, :func:`add_link`, :func:`remove_link`, :func:`delete_object`, :func:`merge`,
  :func:`undo_effects`): the primitive changes. One action can also set a property on every record linked to its object, or create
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
from collections.abc import Collection, Mapping, Sequence
from datetime import date
from types import SimpleNamespace
from typing import TYPE_CHECKING, Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import conditions as C
from . import db as T
from . import graphops as G
from . import attached, knowledge, link_history, link_limits, lists
from . import valid_time as V
from . import notices as NT
from . import webhooks as W
from .auth import ROLES, membership
from .conditions import WIDE as WIDE  # other modules take this from here
from .conditions import Check, Comparison, Condition, Fit, Name, PropName, Scalar, Start, compare
from .conditions import Strict as _Strict
from .conditions import number as _number
from .conditions import plain as _plain
from .conditions import rounded as _rounded  # noqa: F401 (and this)
from .pipeline import _record_ontology_change, ensure_link_type, jsonable, recompute_objects, retire, revive
from .renames import FIXED
from .visibility import EVERYTHING, View, current_names

if TYPE_CHECKING:
    from .interfaces import Target


class ActionError(ValueError):
    """A change that cannot be made. ``status`` is the HTTP status the API should answer with."""

    def __init__(self, message: str, status: int = 422):
        super().__init__(message)
        self.status = status


class AlreadyLinked(ActionError):
    """The two records are linked this way already."""


class LinkedError(ActionError):
    """Refused because of the linked records, which can change while the object itself does not."""


# --------------------------------------------------------------------------- primitive edits
def _object(conn: Connection, ws: str, oid: str | None):
    # Locked (on PostgreSQL) so a check and the edit that relies on it cannot be split by another writer.
    row = conn.execute(sa.select(T.objects).where(
        T.objects.c.workspace_id == ws, T.objects.c.id == oid, T.objects.c.status == "active").with_for_update()).first()
    if row is None:
        raise ActionError("Object not found in this workspace, or it has been merged", 404)
    if why := G.replaced_soon(conn, row):
        raise ActionError(why, 409)
    return row


def _check_property(conn: Connection, type_id: str, prop: str | None) -> str | None:
    """The kind of value that the property holds."""
    t = conn.execute(sa.select(T.object_types).where(T.object_types.c.id == type_id)).mappings().one()
    kinds = {p["name"]: p.get("type") for p in t["properties"]}
    if prop not in kinds:
        raise ActionError(f"{prop!r} is not a property of {t['name']}")
    if prop == t["key_property"]:
        raise ActionError("The identity key cannot be edited; merge objects instead")
    return kinds[prop]


def set_property(conn: Connection, ws: str, oid: str, prop: str, value: Any, actor: str, note: str = "",
                 attaching: bool = False, without: str | None = None) -> dict:
    """Assert a value by hand. Other values stay as inactive history. ``without`` takes one value out of those that are there now."""
    obj = _object(conn, ws, oid)
    kind = _check_property(conn, obj.object_type_id, prop)
    if without is not None:
        had = [x for x in lists.each((obj.properties or {}).get(prop)) if x not in (None, "")]
        if without not in had:
            raise ActionError(f"{prop} does not hold that any more. Load the page again", 409)
        value = [x for x in had if x != without] or None
    if attached.holds(kind) and not attaching and (why := attached.problem(conn, oid, prop, value)):
        raise ActionError(why, 409 if attached.is_held(value) else 422)
    if kind == attached.MANY and (attaching or attached.is_held(value)):  # more of them, beside those that are there
        try:
            value = attached.among(value, (obj.properties or {}).get(prop))
        except attached.AttachError as exc:
            raise ActionError(str(exc), exc.status) from exc
    if isinstance(value, list) and not lists.element(kind):  # its kind can have been changed since an action was saved
        raise ActionError(f"{prop} holds one value, and got a list", 409)
    value = lists.as_kept(value, kind)
    if why := lists.misfit(value, kind):
        raise ActionError(f"{prop} {why}")
    from . import together  # it builds on this module
    beside = together.before_an_edit(conn, ws, obj, prop)
    replaced = knowledge.stop(conn, ws, T.assertions.c.object_id == oid, T.assertions.c.property == prop)
    aid = T.new_id("as")
    conn.execute(T.assertions.insert().values(
        id=aid, workspace_id=ws, object_id=oid, original_object_id=oid, property=prop, value=jsonable(value),
        record_id=None, file_id=None, source_column=None, transform="manual_edit",
        location={"actor": actor, "note": note, **beside}, active=True, created_at=T.now()))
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
        raise AlreadyLinked("This link already exists", 409)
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


def remove_link(conn: Connection, ws: str, link_id: str) -> dict:
    """Take away one link. It stays away when a file states it again, until a person adds it or undoes this."""
    lk = conn.execute(sa.select(T.links, T.link_types.c.name).join(T.link_types, T.link_types.c.id == T.links.c.link_type_id).where(
        T.links.c.workspace_id == ws, T.links.c.id == link_id).with_for_update(of=T.links)).first()
    if lk is None or lk.status != "active":
        raise ActionError("This link is not there any more", 404)
    if any(e.get("projection") == "cashflow" for e in lk.evidence or []):
        raise ActionError("CashFlow works out this link, so it cannot be removed here. Change it in CashFlow", 409)
    link_history.changing_ids(conn, [lk.id])
    conn.execute(T.links.update().where(T.links.c.id == lk.id).values(status="cut", updated_at=T.now()))
    return {"op": "remove_link", "link_id": lk.id, "source_id": lk.source_id, "target_id": lk.target_id, "name": lk.name}


def _put_back(conn: Connection, ws: str, link_id: str) -> None:
    """Undo the removal of a link. It counts again if a file, a document or a person still supports it."""
    lk = conn.execute(sa.select(T.links).where(T.links.c.workspace_id == ws, T.links.c.id == link_id).with_for_update()).first()
    if lk is None or lk.status != "cut":
        raise ActionError("The link that this removed was added again or merged since. Undo that first", 409)
    ends = [lk.source_id, lk.target_id]
    there = conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(
        T.objects.c.id.in_(ends), T.objects.c.status == "active")).scalar_one() == len(ends)
    if lk.evidence and there and (why := link_limits.problem(conn, ws, lk.link_type_id, *ends)):
        raise ActionError(why, 409)
    link_history.changing_ids(conn, [lk.id])
    conn.execute(T.links.update().where(T.links.c.id == lk.id).values(
        status="removed" if not lk.evidence else "active" if there else "dormant", updated_at=T.now()))
    if V.in_use(conn, ws):
        V.settle_links(conn, ends)


def delete_object(conn: Connection, ws: str, oid: str, actor: str) -> dict:
    """Hide an object and its links everywhere. Files that hold it do not bring it back; undoing this does.

    Its values stay stored as they are, so an undo shows what the files say by then."""
    obj = _object(conn, ws, oid)
    t = G._type_map(conn, ws)[obj.object_type_id]
    if t["origin"] in FIXED:
        raise ActionError(f"DataGram fills in {t['name']} itself, so one cannot be deleted here")
    now = T.now()
    conn.execute(T.object_versions.insert().values(
        id=T.new_id("ver"), workspace_id=ws, object_id=oid, version=obj.version + 1, properties={}, job_id=None,
        changed=jsonable({k: {"from": v, "to": None} for k, v in (obj.properties or {}).items()}),
        reason=f"deleted by {actor}", created_at=now))
    conn.execute(T.objects.update().where(T.objects.c.id == oid).values(version=obj.version + 1, properties={}, conflicts=[]))
    r = T.review_tasks.c
    for task in conn.execute(sa.select(r.id, r.payload).where(r.workspace_id == ws, r.kind == "conflict", r.status == "open")).all():
        if (task.payload or {}).get("object_id") == oid:
            conn.execute(T.review_tasks.update().where(r.id == task.id).values(
                status="superseded", resolved_at=now, resolution={"reason": "the object was deleted"}))
    retire(conn, ws, {oid}, "deleted")
    return {"op": "delete_object", "object_id": oid, "type": t["name"], "key": obj.key_value, "title": obj.title,
            "bare": not _has_values(conn, oid)}


def _has_values(conn: Connection, oid: str) -> bool:
    a = T.assertions.c
    return conn.execute(sa.select(a.id).where(a.object_id == oid, a.active.is_(True)).limit(1)).first() is not None


def _bring_back(conn: Connection, ws: str, effect: dict, actor: str) -> None:
    oid = effect["object_id"]
    obj = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == oid).with_for_update()).first()
    if obj is None or obj.status != "deleted":
        raise ActionError(f"{effect['title']} is not deleted any more", 409)
    # As if no file held it: working it out again brings it back when something still does.
    conn.execute(T.objects.update().where(T.objects.c.id == oid).values(status="retired"))
    if effect["bare"]:  # only links and other records mention it
        revive(conn, {oid})
    recompute_objects(conn, ws, {oid}, None, f"undone by {actor}")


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
        elif e["op"] == "remove_link":
            _put_back(conn, ws, e["link_id"])
        elif e["op"] == "delete_object":
            _bring_back(conn, ws, e, actor)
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
                task: dict | None = None, submitted_by: str | None = None, also: Sequence[dict] = ()) -> str:
    """Store a one-off edit in the same history as configured actions, so it can be undone the same way."""
    rid = T.new_id("run")
    shown = {k: effect[k] for k in ("property", "value", "name", "target_id", "merged") if k in effect}
    if also:  # several properties of one record
        shown = {e["property"]: e["value"] for e in (effect, *also)}
    conn.execute(T.action_runs.insert().values(
        id=rid, workspace_id=ws, action_type_id=None, action_name=effect["op"], action_version=1, object_id=object_id,
        parameters=jsonable(shown), status="applied", submitted_by=(submitted_by or user["email"])[:320],
        submitted_by_id=None if task else user["id"], via="agent" if task else "app", decided_by=user["id"],
        review_task_id=task["id"] if task else None, effects=jsonable([effect, *also]), note=note,
        created_at=task["created_at"] if task else T.now(), decided_at=T.now()))
    W.run_changed(conn, ws, rid, "action.applied")
    return rid


# --------------------------------------------------------------------------- action types
MANY_KEY = "many:"  # how the idempotency key of a run starts that is one of several, see ``many``
MAX_LOOKUPS = 5
SHARE = "linked:"  # before the place of a linked edit, among the values that were worked out
MAX_SEVERAL = 100  # values or records in one input
MAX_LINKED = 200  # linked records one edit may change, so a person can still review the list
_NEW_PROPERTY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,79}")


class Parameter(_Strict):
    name: Name
    label: str = Field(default="", max_length=120)
    help: str = Field(default="", max_length=300)  # said next to the input, and to an agent
    section: str = Field(default="", max_length=80)  # a heading above it, for this input and those after it until the next heading
    type: Literal["text", "number", "date", "boolean", "choice", "object", "file"] = "text"
    several: bool = False  # it takes a list: values for a property that holds one, or records to link
    required: bool = True
    choices: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(default_factory=list, max_length=50)
    object_type_id: str | None = Field(default=None, max_length=40)
    start: Start | None = None  # what the form opens with. A request without the input is not given it
    asked_if: list[Condition] = Field(default_factory=list, max_length=5)  # all must hold, or the input is not asked for
    only: list[Fit] = Field(default_factory=list, max_length=5)  # which records can be chosen: those that meet all

    @model_validator(mode="after")
    def _choices(self) -> Parameter:
        if (self.type == "choice") != bool(self.choices):
            raise ValueError("choices are required for a choice parameter, and only allowed there")
        if self.only and not self.object_type_id:
            raise ValueError("only an input for an object of one type can say which records fit")
        if self.start and self.type in ("object", "file"):
            raise ValueError(f"an input for {'an object' if self.type == 'object' else 'a file'} cannot start with a value")
        if self.several and self.type == "boolean":
            raise ValueError("an input for yes or no takes one value")
        return self


class LookupInput(_Strict):
    """What one input of a saved query, or one name in a formula, is filled with. Left blank, a query uses the value it
    starts with, and a formula has no value there."""
    name: PropName
    parameter: Name | None = None
    property: PropName | None = None  # of the object
    value: Scalar | None = None
    special: Literal["object_id", "today"] | None = None
    lookup: Name | None = None  # what a lookup above this one found

    @model_validator(mode="after")
    def _one_source(self) -> LookupInput:
        if sum(x is not None for x in (self.parameter, self.property, self.value, self.special, self.lookup)) != 1:
            raise ValueError("an input takes exactly one of parameter, property, value, special or lookup")
        return self


class Lookup(_Strict):
    """One value that is found when the action runs, for checks and edits: what a saved query or a formula works
    out, or a property of a record that the person chose. See ``lookups``."""
    name: Name
    label: str = Field(default="", max_length=120)
    query: str | None = Field(default=None, max_length=40)  # the id of the saved query
    chosen: Name | None = None  # the input that holds the record, instead of a query
    property: PropName | None = None  # of that record
    formula: str | None = Field(default=None, min_length=1, max_length=1000)  # over ``inputs``, by their names
    function: Name | None = None  # in code, which can read records
    type: Literal["number", "text", "date"] = "number"
    inputs: list[LookupInput] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def _once(self) -> Lookup:
        if len({i.name for i in self.inputs}) != len(self.inputs):
            raise ValueError("an input can be filled in once")
        if sum(x is not None for x in (self.query, self.chosen, self.formula, self.function)) != 1 or (self.chosen is None) != (self.property is None):
            raise ValueError("a lookup takes a saved query, a formula, a function, or the property of a chosen record")
        if self.chosen and self.inputs:
            raise ValueError("only a saved query, a formula or a function has inputs")
        return self


class Only(Comparison):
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


class EachInput(LookupInput):
    """What one input of the function is filled with. ``linked`` is a property of the records: all their values, as a list."""
    linked: PropName | None = None

    @model_validator(mode="after")
    def _one_source(self) -> EachInput:
        if sum(x is not None for x in (self.parameter, self.property, self.value, self.special, self.lookup, self.linked)) != 1:
            raise ValueError("an input takes exactly one of parameter, property, value, special, lookup or linked")
        return self


class Each(_Strict):
    """A function in code that gives a list: one value for each of the records, in the order they have. See ``shares``."""
    function: Name
    inputs: list[EachInput] = Field(min_length=1, max_length=10)
    sort_by: PropName | None = None  # of the records. Those without a value come last

    @model_validator(mode="after")
    def _once(self) -> Each:
        if len({i.name for i in self.inputs}) != len(self.inputs):
            raise ValueError("an input can be filled in once")
        return self


class LinkedEdit(_Sets):
    """Set ``property`` on every record linked to the object, or only on those where ``only_if`` holds.

    With ``then``, the records changed are the ones linked to those, one link further away. With ``each``, every record
    gets a value of its own, which a function works out over all of them together."""
    op: Literal["set_linked"]
    link_type_id: str = Field(max_length=40)
    direction: Literal["out", "in"] | None = None  # "out" when the action's object is the link's source
    object_type_id: str | None = Field(default=None, max_length=40)  # of the records it changes, filled in on saving
    then: Step | None = None
    only_if: Only | None = None
    each: Each | None = None

    @model_validator(mode="after")
    def _one_source(self) -> LinkedEdit:
        if sum(x is not None for x in (self.parameter, self.lookup, self.value, self.special, self.each)) != 1:
            raise ValueError("an edit of linked records takes exactly one of parameter, lookup, value, special or each")
        return self


class LinkEdit(_Strict):
    op: Literal["add_link"]
    name: str = Field(min_length=1, max_length=100)
    parameter: Name


class UnlinkEdit(_Strict):
    """Remove the link between the object and the one that ``parameter`` holds."""
    op: Literal["remove_link"]
    link_type_id: str = Field(max_length=40)
    direction: Literal["out", "in"] | None = None  # "out" when the action's object is the link's source
    object_type_id: str | None = Field(default=None, max_length=40)  # of the other end, filled in on saving
    parameter: Name


class DeleteEdit(_Strict):
    """Delete the object, after the other edits."""
    op: Literal["delete_object"]


class CreateEdit(_Strict):
    """Create a record that is linked to the object. The type and the link are stored ones, or new names.

    In an action that starts from nothing, the record is what the action is about, and it has no link."""
    op: Literal["create_object"]
    object_type_id: str | None = Field(default=None, max_length=40)
    new_type: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9 ]{1,58}[A-Za-z0-9]$")
    link_type_id: str | None = Field(default=None, max_length=40)
    link_name: str | None = Field(default=None, min_length=1, max_length=100)
    direction: Literal["out", "in"] | None = None  # "out" when the action's object is the link's source
    key: Name | None = None  # the parameter that identifies the record; DataGram numbers it when blank
    if_exists: Literal["change"] | None = None  # what to do with a record that has the key already. None: refuse
    values: list[_Sets] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def _one_of_each(self) -> CreateEdit:
        if (self.object_type_id is None) == (self.new_type is None):
            raise ValueError("a record to create needs exactly one of object_type_id or new_type")
        if self.link_type_id and self.link_name:
            raise ValueError("a record to create takes link_type_id or link_name, not both")
        if len({v.property for v in self.values}) != len(self.values):
            raise ValueError("each property of a new record can be set once")
        if self.if_exists and not self.key:
            raise ValueError("to change a record that is there already, say which input holds its key")
        return self


class CodeEdit(_Strict):
    """Everything that a function in code says: records to change, create, link or delete. It is the only edit of its
    action. An input for a record takes the object itself, as ``object_id``, or one that the person chose."""
    op: Literal["by_function"]
    function: Name
    inputs: list[LookupInput] = Field(default_factory=list, max_length=10)  # an input that takes a blank can be left out

    @model_validator(mode="after")
    def _once(self) -> CodeEdit:
        if len({i.name for i in self.inputs}) != len(self.inputs):
            raise ValueError("an input can be filled in once")
        return self


class Notify(_Strict):
    """Tell people in the app once the action is applied. ``message`` can name inputs and lookups in braces, and
    ``{record}`` and ``{by}``."""
    to: Literal["submitted_by", "editors", "owners"] | None = None  # editors: and owners
    members: list[Annotated[str, Field(min_length=3, max_length=320)]] = Field(default_factory=list, max_length=20)
    property: str | None = Field(default=None, min_length=1, max_length=200)  # of the record: it holds a member's email address
    message: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def _someone(self) -> Notify:
        if not self.to and not self.members and not self.property:
            raise ValueError("say who to tell")
        self.members = sorted({m.strip().casefold() for m in self.members})
        return self


class ActionDefinition(_Strict):
    name: Name
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(default="", max_length=1000)
    object_type_id: str = Field(max_length=40)
    starts_from: Literal["object", "nothing"] = "object"  # nothing: it creates one of object_type_id
    parameters: list[Parameter] = Field(default_factory=list, max_length=20)
    lookups: list[Lookup] = Field(default_factory=list, max_length=MAX_LOOKUPS)
    checks: list[Check] = Field(default_factory=list, max_length=20)
    edits: list[Annotated[SetEdit | LinkedEdit | LinkEdit | UnlinkEdit | CreateEdit | DeleteEdit | CodeEdit, Field(discriminator="op")]] = Field(
        min_length=1, max_length=20)
    notify: list[Notify] = Field(default_factory=list, max_length=5)
    required_role: Literal["editor", "owner"] = "editor"
    requires_approval: bool = True

    @model_validator(mode="after")
    def _references(self) -> ActionDefinition:
        params = {p.name: p for p in self.parameters}
        if len(params) != len(self.parameters):
            raise ValueError("parameter names must be unique")
        for c in (x for k in self.checks for x in k.every()):
            if unknown := {c.parameter, c.with_parameter} - params.keys() - {None}:
                raise ValueError(f"check reads unknown parameter {min(filter(None, unknown))!r}")
        self._lists_and_files(params)
        self._form()
        uses = [v for e in self.edits if not isinstance(e, DeleteEdit | CodeEdit) for v in (e.values if isinstance(e, CreateEdit) else [e])]
        found = {k.name for k in self.lookups}
        if len(found) != len(self.lookups) or found & params.keys():
            raise ValueError("each lookup needs a name of its own")
        wanted = {x.lookup for c in self.checks for x in c.every()} | self.set_from_lookups()
        handed: list[LookupInput] = [i for e in self.edits if isinstance(e, LinkedEdit) and e.each for i in e.each.inputs]
        handed += [i for e in self.edits if isinstance(e, CodeEdit) for i in e.inputs]
        wanted |= {i.lookup for i in handed}
        wanted |= {s for n in self.notify for s in NT.SLOT.findall(n.message)} & found
        if slots := NT.unknown_slots(self):
            raise ValueError(f"a message names {{{min(slots)}}}, which is not an input of this action")
        if unknown := wanted - found - {None}:
            raise ValueError(f"unknown lookup {min(filter(None, unknown))!r}")
        if unused := found - wanted - {i.lookup for k in self.lookups for i in k.inputs}:
            raise ValueError(f"nothing uses the lookup {min(unused)!r}")
        for i in (i for part in (*(k.inputs for k in self.lookups), handed) for i in part if i.parameter):
            if i.parameter not in params:
                raise ValueError(f"a lookup or function reads unknown parameter {i.parameter!r}")
        above: set[str] = set()
        for k in self.lookups:
            if late := {i.lookup for i in k.inputs if i.lookup} - above:
                raise ValueError(f"{k.name!r} can only use what is looked up above it, and {min(late)!r} is not")
            above.add(k.name)
            if k.chosen and (k.chosen not in params or not params[k.chosen].object_type_id):
                raise ValueError(f"{k.chosen!r} must be an input for an object of one type, to read a property of it")
        for u in uses:
            if u.parameter and u.parameter not in params:
                raise ValueError(f"edit reads unknown parameter {u.parameter!r}")
            if isinstance(u, LinkEdit | UnlinkEdit) and params[u.parameter].type != "object":
                raise ValueError(f"{u.op} needs an object parameter")
            if isinstance(u, _Sets) and u.parameter and params[u.parameter].type == "object":
                raise ValueError("an object parameter can only be used by add_link and remove_link. To save one of its properties, use a lookup")
        for e in self.edits:
            if isinstance(e, CreateEdit) and e.key and (e.key not in params or params[e.key].type not in ("text", "number")):
                raise ValueError("the key of a new record must be a text or number parameter")
        targets = [(*(x for s in _steps(e) for x in (s.link_type_id, s.direction)), e.property) if isinstance(e, LinkedEdit)
                   else (e.property,) for e in self.edits if isinstance(e, _Sets)]
        if len(set(targets)) != len(targets):
            raise ValueError("an action can set each property once")
        ops = [e.op for e in self.edits]
        if "delete_object" in ops and (ops.count("delete_object") > 1 or {"add_link", "remove_link", "create_object"} & set(ops)):
            raise ValueError("an action that deletes its object can set properties first, but not link it or create records for it")
        if "by_function" in ops and len(ops) > 1:
            raise ValueError("a function that decides what changes is the only edit of its action")
        if self.starts_from == "nothing":
            self._from_nothing(ops)
        return self

    def _lists_and_files(self, params: dict[str, Parameter]) -> None:
        """Where an input that takes several values, or a file, can go."""
        alone = [("a lookup or function", i.parameter) for k in self.lookups for i in k.inputs] + [("a lookup", k.chosen) for k in self.lookups]
        for e in self.edits:
            if isinstance(e, CodeEdit) or isinstance(e, LinkedEdit) and e.each:
                alone += [("a function", i.parameter) for i in (e.inputs if isinstance(e, CodeEdit) else e.each.inputs if e.each else [])]
            if isinstance(e, CreateEdit):
                alone.append(("the key of a record", e.key))
        for what, name in alone:
            if name in params and (params[name].several or params[name].type == "file"):
                raise ValueError(f"{name!r} is {'a file' if params[name].type == 'file' else 'a list'}, and {what} takes one value")
        for c in (*(x for k in self.checks for x in k.every()), *(x for p in self.parameters for x in (*p.asked_if, *p.only))):
            if c.with_parameter and c.with_parameter in params and params[c.with_parameter].several and c.op not in ("eq", "ne"):
                raise ValueError(f"{c.with_parameter!r} is a list, so something can be one of it, but not more or less than it")
        saved = [v.parameter for e in self.edits for v in (e.values if isinstance(e, CreateEdit) else [e]) if isinstance(v, _Sets) and not isinstance(v, LinkedEdit)]
        if wrong := next((p.name for p in self.parameters if p.type == "file" and saved.count(p.name) != 1), None):
            raise ValueError(f"the file in {wrong!r} has to be saved in one property, of the object or of the record it creates")
        if any(isinstance(e, LinkedEdit) and e.parameter in params and params[e.parameter].type == "file" for e in self.edits):
            raise ValueError("a file belongs to one record, so it cannot be saved on every linked one")

    def _form(self) -> None:
        """An input can only depend on the ones before it, so there is always an order in which to ask."""
        before: set[str] = set()
        for p in self.parameters:
            for c in (*p.asked_if, *p.only):
                if isinstance(c, Condition) and c.lookup:
                    raise ValueError("what is looked up comes after the inputs, so it cannot decide which ones are asked")
                if late := {getattr(c, "parameter", None), c.with_parameter} - before - {None}:
                    raise ValueError(f"{p.name!r} can only depend on an input above it, and {min(filter(None, late))!r} is not")
            if p.start and p.start.value is not None:
                clean(p, p.start.value)
            if p.start and p.start.special and p.type != "text" and (p.start.special, p.type) != ("today", "date"):
                raise ValueError(f"{p.name!r} cannot start with that")
            before.add(p.name)

    def _from_nothing(self, ops: list[str]) -> None:
        made = [e for e in self.edits if isinstance(e, CreateEdit)]
        if len(made) != 1 or set(ops) - {"create_object", "add_link"}:
            raise ValueError("an action that starts from nothing creates one record, and can link it to others")
        if made[0].object_type_id != self.object_type_id or made[0].link_type_id or made[0].link_name:
            raise ValueError("the record it creates has the object_type_id of the action, and no link of its own")
        if C.reads(self.model_dump(exclude_none=True)) or any(
                k.query or any(i.property or i.special == "object_id" for i in k.inputs) for k in self.lookups):
            raise ValueError("an action that starts from nothing has no object to check, to work something out from or to ask a saved query about")

    def set_from_lookups(self) -> set[str]:
        """The lookups whose value is written somewhere or told to people, and not only checked."""
        written = {v.lookup for e in self.edits for v in (e.values if isinstance(e, CreateEdit) else [e])
                   if isinstance(v, _Sets) and v.lookup}
        return written | {s for n in self.notify for s in NT.SLOT.findall(n.message)} & {k.name for k in self.lookups}


def _steps(e: LinkedEdit) -> list[LinkedEdit | Step]:
    """The links that ``e`` follows, in order."""
    return [e, e.then] if e.then else [e]


def stored_action(d: ActionDefinition) -> dict:
    """``d`` as it is saved. ``then`` and lookups are left out where not used, so an older version can still read those."""
    out = d.model_dump(mode="json")
    for name in ("lookups", "notify"):
        if not out[name]:
            del out[name]
    for n in out.get("notify", ()):
        if n["property"] is None:
            del n["property"]
    for k in out.get("lookups", ()):
        for name in ("query", "chosen", "property", "formula", "function"):
            if k[name] is None:
                del k[name]
        for i in k["inputs"]:
            if i["lookup"] is None:
                del i["lookup"]
    if out["starts_from"] == "object":
        del out["starts_from"]
    for p in out["parameters"]:
        for name in ("start", "asked_if", "only", "several", "help", "section"):
            if not p[name]:
                del p[name]
            elif name in ("start", "asked_if", "only"):
                p[name] = _bare(p[name])
    out["checks"] = [_bare(c, ("property", "parameter", "value")) for c in out["checks"]]
    for e in (*out["edits"], *(v for e in out["edits"] for v in e.get("values", ()))):
        for name in ("then", "lookup", "if_exists", "each"):
            if e.get(name, 0) is None:
                del e[name]
        if e.get("each"):
            e["each"] = {**_bare(e["each"]), "inputs": _bare(e["each"]["inputs"])}
        if e.get("op") == "by_function":
            e["inputs"] = _bare(e["inputs"])
    return out


def _bare(part: Any, keep: tuple[str, ...] = ()) -> Any:
    """Without what is blank, but for the names in ``keep``, which a check has always held, and an empty list to compare with."""
    if isinstance(part, list):
        return [_bare(x) for x in part]
    return {k: _bare(v) if k in ("either", "also") else v for k, v in part.items() if k in keep or v is not None and (v != [] or k == "value")}


_KINDS = {"number": "decimal", "date": "date", "boolean": "boolean", "file": attached.KIND}


def _kind(x: Parameter | Lookup | None) -> str:
    """The kind of a new property that is filled in from an input or a lookup."""
    kind = _KINDS.get(x.type if x else "", "text")
    return lists.of(kind) if isinstance(x, Parameter) and x.several else kind


def _suits(e: _Sets, inputs: Mapping[str, Parameter | Lookup], kind: str | None, name: str) -> None:
    """Refuse to save a list where one value goes, or anything but a file in a property that holds one."""
    x = inputs.get(e.source or "")
    if isinstance(x, Parameter) and x.several and not lists.element(kind):
        raise ActionError(f"{x.label or x.name} takes several values, and {e.property} of {name} holds one. Choose a list as its kind under Ontology first")
    if (isinstance(x, Parameter) and x.type == "file") != attached.holds(kind):
        raise ActionError(f"{e.property} of {name} holds a file, so an input for a file has to fill it in" if attached.holds(kind) else
                          f"{e.property} of {name} does not hold a file. Choose that kind for it under Ontology first")


def save_action_type(conn: Connection, ws: str, d: ActionDefinition, user: dict) -> str:
    """Create an action type, or a new version of the one with the same name."""
    about, own, left_out = per_type(conn, ws, d)
    from . import creation  # it builds on this module
    if any(isinstance(e, DeleteEdit) for e in d.edits) and G._type_map(conn, ws).get(about.id, {}).get("origin") in FIXED:
        raise ActionError(f"DataGram fills in {about.name} itself, so an action cannot delete one")
    d = d.model_copy(update={"edits": [
        _shared(about, e) if isinstance(e, LinkedEdit | UnlinkEdit) and about.is_interface else
        _unlinks(conn, ws, about.id, about.name, e) if isinstance(e, UnlinkEdit) else
        _resolve(conn, ws, about.id, about.name, e) if isinstance(e, LinkedEdit) else
        creation.resolve(conn, ws, about, d, e, user) if isinstance(e, CreateEdit) else e for e in d.edits]})
    try:  # with the directions filled in, two edits can turn out to be the same one
        ActionDefinition.model_validate(d.model_dump(mode="json"))
    except ValueError as exc:
        raise ActionError("An action can set each property of the linked records once") from exc
    for p in d.parameters:
        if p.object_type_id and _types_of(conn, ws, p.object_type_id) is None:
            raise ActionError(f"Parameter {p.name!r} names an unknown object type")
    if teams := C.teams(d.model_dump(exclude_none=True)):
        from . import folders  # it builds on this module
        try:
            for fid in sorted(teams):
                folders.stays(conn, ws, fid)
        except LookupError as exc:
            raise ActionError("It asks about the team of a folder that does not exist") from exc
    known = {p["name"] for p in about.properties}
    if missing := next(((p, how) for p, how in C.reads(d.model_dump(exclude_none=True)) if p not in known), None):
        raise ActionError(f"It reads {missing[0]!r} ({missing[1]}), which is not a property of {about.name}")
    from . import forms  # it builds on this module
    forms.check(conn, ws, d)
    sets = set() if about.is_interface else {e.property for e in d.edits if isinstance(e, SetEdit)}  # these may be new
    if strange := {n.property for n in d.notify if n.property} - known - sets:
        raise ActionError(f"It tells the person in {min(strange)!r}, which is not a property of {about.name}")
    types, given = G._type_map(conn, ws), {p.name: p for p in (*d.parameters, *d.lookups)}
    for far in (e for one in (own.values() if about.is_interface else [d]) for e in one.edits if isinstance(e, LinkedEdit) and not e.each):
        other = types[far.object_type_id or ""]
        _suits(far, given, next(p.get("type") for p in other["properties"] if p["name"] == far.property), other["name"])
    if d.lookups:
        from . import lookups  # it builds on this module
        lookups.check(conn, ws, d, about)
    if any(isinstance(e, LinkedEdit) and e.each for e in d.edits):
        from . import shares  # it builds on this module
        for one in own.values() if about.is_interface else [d]:
            shares.check(conn, ws, one)
    if any(isinstance(e, CodeEdit) for e in d.edits) or any(k.function for k in d.lookups):
        if about.is_interface:
            raise ActionError(f"{about.name} covers several types, and a function works on one. Make the action for one type")
        from . import by_function  # it builds on this module
        by_function.check(conn, ws, d)
    if strangers := NT.not_members(conn, ws, {m for n in d.notify for m in n.members}):
        raise ActionError(f"{min(strangers)} is not a member of this workspace, so an action cannot tell them")
    if about.is_interface:
        kinds = {p["name"]: p.get("type") for p in about.properties}
        for e in d.edits:
            for v in e.values if isinstance(e, CreateEdit) else [e] if isinstance(e, SetEdit) else []:
                if v.property not in known:
                    raise ActionError(f"{v.property!r} is not a property of {about.name}. Add it to the interface first")
                _suits(v, given, kinds[v.property], about.name)
        if not own:
            raise ActionError(f"No type of {about.name} can use this action: {next(iter(left_out.values()))}")
    fresh = T.new_id("act")  # before anything that may be there already: a draft makes it again, and it keeps this id
    if not about.is_interface:
        add_properties(conn, ws, d.object_type_id, d.name, [e for e in d.edits if isinstance(e, SetEdit)], [*d.parameters, *d.lookups], user)
    old = conn.execute(sa.select(T.action_types).where(T.action_types.c.workspace_id == ws,
                                                       T.action_types.c.name == d.name)).first()
    # The column must name a real object type. For an interface it holds one of its types; the definition decides.
    values = {"title": d.title, "object_type_id": next(iter(own)), "definition": stored_action(d),
              "status": "active", "updated_at": T.now()}
    if old:
        conn.execute(T.action_types.update().where(T.action_types.c.id == old.id).values(
            version=old.version + 1, **values))
        aid = old.id
    else:
        aid = fresh
        conn.execute(T.action_types.insert().values(id=aid, workspace_id=ws, name=d.name, version=1,
                                                    created_by=user["id"], created_at=T.now(), **values))
    _record_ontology_change(conn, ws, {"op": "update_action_type" if old else "create_action_type", "type": about.name,
                                       "name": d.name}, actor=user["email"])
    return aid


def _shared(about: Target, e: LinkedEdit | UnlinkEdit) -> LinkedEdit | UnlinkEdit:
    """``e`` as an interface keeps it: its link is a shared one, so each type fills in the rest for itself."""
    if e.link_type_id not in about.link_names:
        raise ActionError(f"{e.link_type_id!r} is not a shared link of {about.name}. Add it to the interface first")
    if isinstance(e, UnlinkEdit):
        return e.model_copy(update={"direction": None, "object_type_id": None})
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
    known = {p["name"] for p in G._type_map(conn, ws)[other]["properties"]}
    if e.each and (gone := ({i.linked for i in e.each.inputs} | {e.each.sort_by}) - known - {None}):
        raise ActionError(f"{min(filter(None, gone))!r} is not a property of {G._type_map(conn, ws)[other]['name']}")
    if e.only_if and e.only_if.property not in known:
        raise ActionError(f"{e.only_if.property!r} is not a property of {G._type_map(conn, ws)[other]['name']}")
    return e.model_copy(update={"direction": direction, "object_type_id": other, "then": then})


def _unlinks(conn: Connection, ws: str, type_id: str, name: str, e: UnlinkEdit) -> UnlinkEdit:
    direction, other = _follow(conn, ws, type_id, name, e)
    return e.model_copy(update={"direction": direction, "object_type_id": other})


def _follow(conn: Connection, ws: str, type_id: str, name: str, step: LinkedEdit | UnlinkEdit | Step) -> tuple[str, str]:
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
    params: dict[str, Parameter | Lookup] = {p.name: p for p in parameters}
    known = {p["name"]: p.get("type") for p in t["properties"]}
    new = []
    for e in sets:
        if e.property == t["key_property"]:
            raise ActionError("An action cannot change the identity key")
        if e.property in (former := current_names(t["properties"])):
            raise ActionError(f"{e.property} of {t['name']} is now called {former[e.property]}")
        if e.property not in known:
            if not _NEW_PROPERTY.fullmatch(e.property):
                raise ActionError(f"{e.property!r} cannot be a new property: use letters, digits and underscores")
            kind = "date" if e.special == "today" else _kind(params.get(e.source or ""))
            new.append({"name": e.property, "type": kind, "sources": [f"action {action}"]})
        else:
            _suits(e, params, known[e.property], t["name"])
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
    wanted = [p for p, _ in C.reads(d.model_dump(exclude_none=True))]
    wanted += [x.property for x in (*d.edits, *inputs) if isinstance(x, SetEdit | LookupInput) and x.property]
    wanted += [n.property for n in d.notify if n.property]
    wanted += [i.property for e in d.edits if isinstance(e, LinkedEdit) and e.each for i in e.each.inputs if i.property]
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
        elif isinstance(e, DeleteEdit):
            if t["origin"] in FIXED:
                return f"DataGram fills in {t['name']} itself, so an action cannot delete one"
        elif isinstance(e, CreateEdit):  # only in an action that starts from nothing
            if missing := next((v.property for v in e.values if v.property not in names), None):
                return f"{t['name']} does not say which property is its {missing}"
            if t["origin"] in FIXED or not t["key_property"]:
                return f"An action cannot create a {t['name']}"
            if any(names[v.property] == t["key_property"] for v in e.values):
                return f"{t['key_property']} identifies each {t['name']}, so the key has to fill it in"
            if len({names[v.property] for v in e.values}) != len(e.values):
                return f"It would set the same property of {t['name']} twice"
            e = e.model_copy(update={"object_type_id": t["id"], "values": [
                v.model_copy(update={"property": names[v.property]}) for v in e.values]})
        elif isinstance(e, UnlinkEdit):
            if (way := about.way(t["id"], e.link_type_id)) is None:
                return f"{t['name']} has no {e.link_type_id}"
            try:
                e = _unlinks(conn, ws, t["id"], t["name"], e.model_copy(update=way._asdict()))
            except ActionError as exc:
                return str(exc)
        elif isinstance(e, LinkedEdit):
            if e.link_type_id not in about.link_names:
                return f"{about.name} no longer has a link {e.link_type_id}"
            if e.each:
                e = e.model_copy(update={"each": e.each.model_copy(update={"inputs": [
                    i.model_copy(update={"property": names[i.property]}) if i.property else i for i in e.each.inputs]})})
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
        "notify": [n.model_copy(update={"property": names[n.property]}) if n.property else n for n in d.notify],
        "parameters": [Parameter.model_validate(C.renamed_input(p.model_dump(exclude_none=True), names)) for p in d.parameters],
        "checks": [Check.model_validate(C.renamed(c.model_dump(exclude_none=True), names)) for c in d.checks]})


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
    each = e.each and e.each.model_copy(update={
        "sort_by": e.each.sort_by and now.get(e.each.sort_by, e.each.sort_by),
        "inputs": [i.model_copy(update={"linked": now.get(i.linked, i.linked)}) if i.linked else i for i in e.each.inputs]})
    return _resolve(conn, ws, t["id"], t["name"], e.model_copy(update={
        "property": now.get(e.property, e.property), "only_if": only, "each": each}))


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
    if d.starts_from == "nothing" and not d.object_type_id.startswith("if_"):
        raise ActionError("This action creates another type of record")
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


def _reads(conn: Connection, ws: str, d: ActionDefinition) -> list[list[str]]:
    """Every [type, property] that ``d``, written for one type, reads or sets. What it asks of a record to choose on an
    interface counts for every type of that interface, by the type's own name. A run keeps this list, so later
    versions of the action cannot change who may see the run."""
    from . import interfaces as I  # it builds on this module
    pairs = {(d.object_type_id, x.property) for x in (*d.edits, *(i for k in d.lookups for i in k.inputs))
             if isinstance(x, SetEdit | LookupInput) and x.property}
    pairs |= {(d.object_type_id, i.property) for e in d.edits if isinstance(e, CodeEdit) for i in e.inputs if i.property}
    said = d.model_dump(exclude_none=True)
    pairs |= {(d.object_type_id, p) for p, _ in C.reads(said)}
    for ident, p in C.reads_chosen(said):
        if not ident.startswith("if_"):
            pairs.add((ident, p))
        elif shared := I.target(conn, ws, ident):
            pairs |= {(tid, own) for tid, names in shared.maps.items() if (own := (names or {}).get(p))}
    pairs |= {(d.object_type_id, n.property) for n in d.notify if n.property}
    for e in d.edits:
        if isinstance(e, LinkedEdit):
            pairs |= {(e.object_type_id or "", p) for p in (e.property, e.only_if and e.only_if.property) if p}
            if e.each:
                pairs |= {(e.object_type_id or "", p) for p in (e.each.sort_by, *(i.linked for i in e.each.inputs)) if p}
                pairs |= {(d.object_type_id, i.property) for i in e.each.inputs if i.property}
        if isinstance(e, CreateEdit):
            pairs |= {(e.object_type_id or "", v.property) for v in e.values}
    return [list(p) for p in sorted(pairs)]


def retire_action_type(conn: Connection, ws: str, aid: str) -> None:
    """Its history stays, and its applied runs can still be undone."""
    a = T.action_types
    if not conn.execute(a.update().where(a.c.workspace_id == ws, a.c.id == aid, a.c.status == "active").values(status="retired", updated_at=T.now())).rowcount:
        raise ActionError("Action not found", 404)


def list_action_types(conn: Connection, ws: str, view: View, object_type_id: str | None = None) -> list[dict]:
    """Every action this reader may see, with ``applies_to``: the types it works on, and ``left_out``: why others
    are not among them. A definition holds values, so one that uses a hidden property is left out."""
    types, links = G._type_map(conn, ws), G._link_type_map(conn, ws)
    out, code = [], None
    for r in conn.execute(sa.select(T.action_types).where(
            T.action_types.c.workspace_id == ws, T.action_types.c.status == "active").order_by(T.action_types.c.title)):
        if r.name in view.actions:
            continue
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
        alone = r.definition.get("starts_from") == "nothing"
        if object_type_id and (alone or object_type_id not in on):
            continue
        decides = next((e["function"] for e in r.definition["edits"] if e["op"] == "by_function"), None)
        if decides and code is None:
            from . import code_functions  # it builds on this module
            code = code_functions.ready(conn, ws)
        out.append({**r.definition, "by_function": {"name": decides, "about": code[decides].about if code and decides in code else ""} if decides else None,
                    "starts_from": "nothing" if alone else "object", "id": r.id, "version": r.version, "object_type": name, "applies_to": on,
                    "applies_to_names": [types[t]["name"] for t in on if t in types],
                    "left_out": list(left.values()), "problem": problem,
                    "also_changes": _also_changes(
                        [own[t].model_dump(mode="json") for t in ([object_type_id] if object_type_id else on)]
                        if ident.startswith("if_") else [r.definition], types, links),
                    "deletes": any(e["op"] == "delete_object" for e in r.definition["edits"]),
                    "unlinks": [{"link": links.get(e["link_type_id"], {}).get("name") or e["link_type_id"],
                                 "type": types.get(e["object_type_id"], {}).get("name"), "parameter": e["parameter"]}
                                for e in r.definition["edits"] if e["op"] == "remove_link"],
                    "creates": [{"type": types.get(e["object_type_id"], {}).get("name") or name,
                                 "link": links.get(e["link_type_id"], {}).get("name"),
                                 "properties": [v["property"] for v in e["values"]],
                                 "or_changes": e["key"] if e.get("if_exists") else None}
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
    labels = {p["name"]: p["label"] for p in d["parameters"]}
    props = {}
    if several := d.get("starts_from") == "nothing" and d["object_type_id"].startswith("if_"):
        props[TYPE] = {"type": "string", "enum": d["applies_to_names"], "description": "Which type of record to create"}
    for p in d["parameters"]:
        spec = dict(kinds.get(p["type"], {"type": "string"}))
        if p["type"] == "choice":
            spec["enum"] = p["choices"]
        spec["description"] = p["label"] or p["name"].replace("_", " ")
        if p.get("help"):
            spec["description"] += f": {p['help'].rstrip('. ')}"
        if p["type"] == "object":
            spec["description"] += " (an object ID)"
        if p["type"] == "file":
            spec["description"] += " (a file that a person uploads in DataGram. An agent cannot give one)"
        if p.get("several"):
            said = spec.pop("description")
            spec = {"type": "array", "items": spec, "minItems": 1, "maxItems": _most(p["type"]), "description": said}
        if p.get("only"):
            spec["description"] += ". Only a record where " + " and ".join(C.in_words(c, labels) for c in p["only"])
        if p.get("asked_if"):
            spec["description"] += (". Give it" + (", and it is required," if p["required"] else "") + " only if "
                                    + " and ".join(C.in_words(c, labels) for c in p["asked_if"]))
        props[p["name"]] = spec
    return {"type": "object", "properties": props, "required": [*([TYPE] if several else []), *(p["name"] for p in d["parameters"] if p["required"] and not p.get("asked_if"))],
            "additionalProperties": False}


TYPE = "_type"  # the input that says which type of an interface a new record is. No parameter can have this name


def _new_record(conn: Connection, ws: str, d: ActionDefinition, given: dict) -> tuple[Any, dict, dict]:
    """What an action that starts from nothing has in place of its object, its other inputs, and the type as an input."""
    given, types = dict(given), G._type_map(conn, ws)
    want = given.pop(TYPE, None)
    if not d.object_type_id.startswith("if_"):
        if want is not None:
            raise ActionError(f"Unknown inputs: {TYPE}")
        t = types[d.object_type_id]
        said = {}
    else:
        _, own, left_out = per_type(conn, ws, d)
        names = {types[i]["name"]: types[i] for i in own}
        if want is None:
            raise ActionError(f"Say in {TYPE} which type of record to create: {', '.join(sorted(names))}")
        found = names.get(str(want)) or next((t for t in names.values() if t["id"] == want), None)
        if found is None:
            why = next((w for i, w in left_out.items() if want in (i, types[i]["name"])), None)
            raise ActionError(f"This action cannot be used here: {why}" if why else f"{TYPE} must be one of: {', '.join(sorted(names))}")
        t, said = found, {TYPE: found["name"]}
    return SimpleNamespace(id=None, object_type_id=t["id"], title=f"new {t['name']}", properties={}), given, said


def _most(kind: str) -> int:
    return attached.MOST if kind == "file" else MAX_SEVERAL


def clean(p: Parameter, v: Any) -> Any:
    """What ``p`` is given and is not blank, as it is stored. Whether an object is there is not asked."""
    if not p.several:
        return _clean(p, v)
    found: dict[str, Any] = {}
    for x in lists.each(v):
        words = p.type in ("text", "choice") and isinstance(x, str)
        if words:
            x = " ".join(x.split())  # as a list keeps it, so that the checks see what is written down
        if x not in (None, ""):
            x = _clean(p, next((c for c in p.choices if " ".join(c.split()) == x), x) if words else x)
            x = " ".join(x.split()) if words else x
            found.setdefault(str(x).casefold(), x)
    if len(found) > (most := _most(p.type)):
        raise ActionError(f"{p.label or p.name} takes up to {most} {'files' if p.type == 'file' else 'values'}")
    return [*found.values()]


def _clean(p: Parameter, v: Any) -> Any:
    label = p.label or p.name
    if p.type == "boolean":
        if not isinstance(v, bool):
            raise ActionError(f"{label} must be true or false")
        return v
    if p.type == "number":
        number = None if isinstance(v, bool) else _number(v)
        if number is None:
            raise ActionError(f"{label} must be a number")
        return _plain(number)
    if not isinstance(v, str) or len(v) > 2000:
        raise ActionError(f"{label} must be text of at most 2,000 characters")
    if p.type == "date":
        try:
            return date.fromisoformat(v).isoformat()
        except ValueError as exc:
            raise ActionError(f"{label} must be a date such as 2026-12-31") from exc
    if p.type == "choice" and v not in p.choices:
        raise ActionError(f"{label} must be one of: {', '.join(p.choices)}")
    if p.type == "file" and attached.number(v) is None:
        raise ActionError(f"{label} is a file. A person has to upload it on the page of the action")
    return v


def _clean_parameters(conn: Connection, ws: str, d: ActionDefinition, given: dict, obj: Any, who: dict) -> dict:
    """The inputs as they are stored. ``obj`` is None where the form is the same for every object, see ``conditions.varies``."""
    unknown = set(given) - {p.name for p in d.parameters}
    if unknown:
        raise ActionError(f"Unknown inputs: {', '.join(sorted(map(str, unknown)))}")
    props = (obj.properties or {}) if obj else {}
    out: dict[str, Any] = {}
    for p in d.parameters:
        v = given.get(p.name)
        label = p.label or p.name
        if not all(c.holds(props, out, who) for c in p.asked_if):
            if v not in (None, "", []):  # it depends on what changed since, or on an input that was mistyped, so say it
                raise ActionError(f"{label} is not asked for in this case, so leave it out", 409)
            continue
        v = None if v in (None, "", []) else clean(p, v)
        if v in (None, []):
            if p.required:
                raise ActionError(f"{label} is required")
            continue
        for one in sorted(lists.each(v)) if p.type == "object" else ():  # locked in one order, whoever asks
            other = _object(conn, ws, one)
            if p.object_type_id and other.object_type_id not in (_types_of(conn, ws, p.object_type_id) or ()):
                raise ActionError(f"{label} is the wrong type of object")
            if p.only:
                from . import forms  # it builds on this module
                forms.refuse_unfit(conn, ws, p, other, props, out)
        out[p.name] = v
    return out


def who_asks(conn: Connection, ws: str, email: str, user_id: str | None) -> dict:
    """What a condition can know about the person who asks. Nothing for an agent or a rule."""
    from . import folders  # it builds on this module
    return {"email": email, "role": membership(conn, ws, {"id": user_id}), "team": folders.teams_of(conn, ws, user_id)} if user_id else {}


def _run_checks(d: ActionDefinition, obj, given: dict, who: dict) -> None:
    """``given`` holds the inputs and what the lookups found."""
    for c in d.checks:
        if not c.passes(obj.properties or {}, given, who):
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


def _to_remove(conn: Connection, ws: str, e: UnlinkEdit, object_id: str, other: str) -> str:
    """The link that ``e`` removes."""
    source, target = (object_id, other) if e.direction == "out" else (other, object_id)
    k = T.links.c
    lid = conn.execute(sa.select(k.id).where(k.workspace_id == ws, k.link_type_id == e.link_type_id, k.status == "active",
                                             k.source_id == source, k.target_id == target)).scalar()
    if lid is None:
        at = dict(conn.execute(sa.select(T.objects.c.id, T.objects.c.title).where(T.objects.c.id.in_([object_id, other]))).all())
        raise LinkedError(f"{at[object_id]} and {at[other]} do not have this link", 409)
    return lid


def _check_removals(conn: Connection, ws: str, d: ActionDefinition, object_id: str | None, params: dict) -> None:
    """Refuse to remove a link that is not there, while the person or agent can still correct it."""
    for e in d.edits:
        if isinstance(e, UnlinkEdit) and e.parameter in params:
            for other in lists.each(params[e.parameter]):
                _to_remove(conn, ws, e, object_id or "", other)


def _ids(linked: list[list]) -> list[list[str]]:
    return [[r.id for r in rows] for rows in linked]


def linked_records(conn: Connection, ws: str, name: str, object_id: str, view: View,
                   given: Collection[str] = ()) -> list[dict]:
    """The linked records that running the action on this object would change, for the person about to run it.

    ``given`` names the inputs they filled in that are optional, or not always asked for."""
    row = conn.execute(sa.select(T.action_types.c.definition).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.name == name, T.action_types.c.status == "active")).first()
    if row is None or name in view.actions:
        raise ActionError(f"There is no action named {name!r}", 404)
    obj = _object(conn, ws, object_id)
    d = _for_object(conn, ws, ActionDefinition.model_validate(row.definition), obj.object_type_id)
    if not view.allows_run(obj.object_type_id, {}, d.model_dump(mode="json")):
        raise ActionError("This action uses a property that is hidden from you", 403)
    types = G._type_map(conn, ws)
    edits = [e for e in d.edits if isinstance(e, LinkedEdit)]
    inputs = {p.name for p in d.parameters if p.required and not p.asked_if} | set(given)
    return [{"property": e.property, "type": types[e.object_type_id or ""]["name"],
             "records": [{"id": r.id, "title": r.title} for r in rows]}
            for e, rows in zip(edits, _linked(conn, ws, d, obj.id, inputs, lock=False), strict=True)]


def about_to_run(conn: Connection, ws: str, name: str, object_id: str | None, parameters: dict,
                 view: View, who: dict) -> tuple[ActionDefinition, Any, dict]:
    """The definition, object and inputs of an action that a person has open and may run. Changes nothing."""
    a = T.action_types.c
    row = conn.execute(sa.select(a.definition).where(a.workspace_id == ws, a.name == name, a.status == "active")).first()
    d = ActionDefinition.model_validate(row.definition) if row and name not in view.actions else None
    if d and d.starts_from == "nothing" and object_id is None:
        obj, parameters, _ = _new_record(conn, ws, d, parameters)
    else:
        obj = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == object_id,
                                                      T.objects.c.status == "active")).first()
    if d is None or obj is None:
        raise ActionError("The action or the object was not found", 404)
    d = _for_object(conn, ws, d, obj.object_type_id)
    if not view.allows_run(obj.object_type_id, {}, d.model_dump(mode="json")):
        raise ActionError("This action uses a property that is hidden from you", 403)
    params = _clean_parameters(conn, ws, d, parameters, obj, who)
    return d, obj, params


def exact(v: Any) -> Any:
    """A whole number that a browser cannot hold, as text, so that the page sends back the same digits."""
    if isinstance(v, list):
        return [exact(x) for x in v]
    return str(v) if isinstance(v, int) and abs(v) > 2 ** 53 - 1 else v


def _lookups(conn: Connection, ws: str, d: ActionDefinition, obj, params: dict,
             seen: dict | None = None) -> tuple[dict, dict, list[list[str]]]:
    """The inputs with what the lookups found, the found values that are written, and the properties behind them.

    With ``seen``, the values that a person was shown, anything else is refused: nobody agrees to a value they did not see."""
    seen = seen and {k: v for k, v in seen.items() if ":" not in k}  # the rest is not from a lookup
    if not d.lookups:
        return params, {}, []
    from . import lookups  # it builds on this module
    found, reads, given = lookups.work_out(conn, ws, d, obj, params)
    written = {k: found.get(k) for k in sorted(d.set_from_lookups())}
    if seen is not None and {k: exact(v) for k, v in jsonable(written).items()} != {k: exact(v) for k, v in seen.items()}:
        raise ActionError("What was worked out for this action is not the same any more. Look at the new value and send it again", 409)
    return given, written, reads


def _shares(conn: Connection, ws: str, d: ActionDefinition, obj, given: dict, linked: list[list], seen: dict | None = None) -> dict[str, dict]:
    """For each linked edit with a function, by ``SHARE`` and its place, the value that each record gets. A record that keeps
    what it has is not in it. ``seen`` is as for ``_lookups``."""
    if not any(isinstance(e, LinkedEdit) and e.each for e in d.edits):
        return {}
    from . import shares  # it builds on this module
    out = shares.work_out(conn, ws, d, obj, given, linked)

    def said(all_of_them: dict) -> dict:
        return {k: {i: exact(v) for i, v in jsonable(part).items()} for k, part in all_of_them.items() if k.startswith(SHARE) and part}
    if seen is not None and said(out) != said(seen):
        raise ActionError("What was worked out for the linked records is not the same any more. Look at the new values and send it again", 409)
    return out


def _one_at_a_time(conn: Connection, action_type_id: str, d: ActionDefinition) -> None:
    """Runs of an action with a lookup, or of one that a function decides, wait for each other. Otherwise two at once could both pass a check on a total
    that each of them changes. Before any object is locked."""
    if d.lookups or any(isinstance(e, CodeEdit) for e in d.edits):
        a = T.action_types.c
        conn.execute(sa.select(a.id).where(a.id == action_type_id).with_for_update(key_share=True)).all()


def _apply(conn: Connection, ws: str, d: ActionDefinition, obj, given: dict, submitted_by: str, actor: str,
           note: str, linked: list[list], reads: list[list[str]], shares: dict[str, dict],
           plan: list[dict], run_id: str) -> list[dict]:
    effects = []
    for p in d.parameters:
        if p.type == "file" and p.name in given:
            held = [attached.Held(x, run_id) for x in lists.each(given[p.name])]
            given = {**given, p.name: held if p.several else held[0]}
    left = iter(enumerate(linked))

    def value_of(e: _Sets) -> Any:
        if e.source:
            return given[e.source]
        if e.special:
            return T.now().date().isoformat() if e.special == "today" else submitted_by
        return e.value
    there = False  # the record that an action from nothing is about was there already
    now: dict[tuple[str, str], Any] = {}  # set by this run already: two links can lead to the same record
    about = obj.id  # in an action that starts from nothing, the record it creates
    for e in sorted(d.edits, key=lambda e: 0 if isinstance(e, CreateEdit) and about is None else 2 if isinstance(e, DeleteEdit) else 1):
        if isinstance(e, DeleteEdit):
            effects.append(delete_object(conn, ws, about, actor))
            continue
        if isinstance(e, CodeEdit):
            from . import by_function  # it builds on this module
            effects += by_function.apply(conn, ws, plan, actor, f"{d.title}: {obj.title}. {note}".strip()[:500])
            continue
        if isinstance(e, UnlinkEdit):
            for other in lists.each(given[e.parameter]) if e.parameter in given else ():
                effects.append(remove_link(conn, ws, _to_remove(conn, ws, e, about, other)))
            continue
        place, rows = next(left) if isinstance(e, LinkedEdit) else (0, [])
        if isinstance(e, LinkEdit):
            several = isinstance(given.get(e.parameter), list)
            for other in lists.each(given[e.parameter]) if e.parameter in given else ():
                try:
                    effects.append(add_link(conn, ws, about, other, e.name, actor))
                except AlreadyLinked:
                    if not there and not several:  # of several, those that are linked already stay so
                        raise
            continue
        why = f"{d.title}: {obj.title}. {note}".strip()[:500]
        if isinstance(e, CreateEdit):
            from . import creation  # it builds on this module
            oid, done = creation.create_or_change(
                conn, ws, e, obj.id, given.get(e.key or ""),
                {v.property: value_of(v) for v in e.values if not v.source or v.source in given}, actor, why)
            effects += done
            if about is None:
                about, there = oid, not _created(done)
            continue
        if e.source and e.source not in given:
            continue  # an optional input left blank changes nothing
        value = value_of(e)
        if isinstance(e, SetEdit):
            effects.append(set_property(conn, ws, obj.id, e.property, value, actor, note))
            continue
        for r in rows:
            if isinstance(e, LinkedEdit) and e.each:
                if (value := shares[f"{SHARE}{place}"].get(r.id)) is None:
                    continue
            if now.get((r.id, e.property), (r.properties or {}).get(e.property)) != jsonable(value):
                effects.append({**set_property(conn, ws, r.id, e.property, value, actor, why), "object_type_id": r.object_type_id})
                now[r.id, e.property] = jsonable(value)
    if not effects and any(isinstance(e, CreateEdit) for e in d.edits):
        raise ActionError("Nothing to change: the record is there already, with these values", 409)
    if not effects:
        raise ActionError("Nothing to change: the inputs are blank, or no linked record needs it", 409 if linked else 422)
    effects[0]["reads"] = [*_reads(conn, ws, d), *reads]
    return effects


def submit(conn: Connection, ws: str, name: str, object_id: str | None, parameters: dict, *, submitted_by: str,
           user: dict | None, role: str | None, view: View, note: str = "",
           idempotency_key: str | None = None, via: str = "agent", rule: dict | None = None,
           expected: list[list[str]] | None = None, worked_out: dict | None = None, task: str | None = None,
           fits: list[str | None] | None = None, only_try: bool = False, files: bool = False) -> dict:
    """Submit an action. ``user`` is None for an agent or a rule (``via``), whose run always waits for approval.
    ``object_id`` is None for an action that starts from nothing.

    ``rule`` is the ``rule_id`` that asks and the properties it ``reads``; two rules never share a request.
    ``expected`` is the linked records the person was shown, and ``worked_out`` the values of lookups; if they are not
    the same any more, nothing is done. The same goes for ``fits``, the records that are changed instead of created.
    ``task`` is the request for approval that this run is one part of. The caller writes it.
    ``only_try`` checks it as it is now, also if the same was asked before. The caller rolls it back.
    ``files``: this agent is a program, which can send a file before it asks."""
    via = "app" if user else via
    row = conn.execute(sa.select(T.action_types).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.name == name,
        T.action_types.c.status == "active")).first()
    if row is None or name in view.actions:
        raise ActionError(f"There is no action named {name!r}", 404)
    d = ActionDefinition.model_validate(row.definition)
    if user and ROLES[role or "viewer"] < ROLES[d.required_role]:
        raise ActionError(f"This action needs the {d.required_role} role", 403)
    from . import creation  # it builds on this module
    alone = d.starts_from == "nothing"
    if alone == bool(object_id):
        raise ActionError("This action creates a new record, so it is not run on an object" if alone else
                          "Say which object to run this action on")
    creation.lock_types(conn, d)
    _one_at_a_time(conn, row.id, d)
    said: dict = {}
    if alone:
        obj, parameters, said = _new_record(conn, ws, d, parameters)
    else:
        obj = _object(conn, ws, object_id or "")
    d = _for_object(conn, ws, d, obj.object_type_id)
    if alone:
        creation.lock_types(conn, d)
    if not view.allows_run(obj.object_type_id, {}, d.model_dump(mode="json")):
        raise ActionError("This action uses a property that is hidden from you", 403)
    who = who_asks(conn, ws, submitted_by, user["id"] if user else None)
    params = _clean_parameters(conn, ws, d, parameters, obj, who)
    asked = jsonable({**params, **said})
    same = [T.action_runs.c.workspace_id == ws]
    if idempotency_key:
        same.append(T.action_runs.c.idempotency_key == idempotency_key)
    else:  # an agent that repeats itself gets its waiting request back, not a second one
        same += [T.action_runs.c.via == via, T.action_runs.c.status == "waiting", T.action_runs.c.action_name == name,
                 T.action_runs.c.object_id == object_id, T.action_runs.c.submitted_by == submitted_by]
    if not only_try and (idempotency_key or user is None):
        for seen in conn.execute(sa.select(T.action_runs, T.review_tasks.c.payload).select_from(T.action_runs.outerjoin(
                T.review_tasks, T.review_tasks.c.id == T.action_runs.c.review_task_id)).where(*same)).mappings():
            if rule and (seen["payload"] or {}).get("rule_id") != rule["rule_id"]:
                continue
            if (seen["action_name"], None if alone else seen["object_id"], seen["parameters"]) == (name, object_id, asked):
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
    _run_checks(d, obj, given, who)
    linked = _linked(conn, ws, d, obj.id, params)
    if expected is not None and _ids(linked) != expected:
        raise ActionError("The linked records are not the ones you were shown. Check the new list and send it again", 409)
    shares = _shares(conn, ws, d, obj, given, linked, worked_out)
    from . import by_function  # it builds on this module
    plan, behind = by_function.work_out(conn, ws, d, obj, given, worked_out)
    reads = [*reads, *behind]
    written = {**written, **shares, **({by_function.CODE: by_function.digest(plan)} if plan else {})}
    there = [r and r.id for r in creation.check(conn, ws, d, params, obj.id)]
    if fits is not None and fits != there:
        raise ActionError(creation.MOVED + " Look again and send it again", 409)
    _check_removals(conn, ws, d, obj.id, params)
    waits = user is None or d.requires_approval
    rid = T.new_id("run")
    for p in d.parameters:
        if p.type != "file" or p.name not in params:
            continue
        if user is None and not files:
            raise ActionError(f"{p.label or p.name} is a file. A person has to run this action with it")
        for one in lists.each(params[p.name]):
            if why := attached.hold(conn, ws, one, rid, p.name, submitted_by):
                raise ActionError(f"{p.label or p.name}: {why}" if not p.several else f"{p.label or p.name}, {attached.named(one)}: {why}", 409)
    effects = [] if waits else _apply(conn, ws, d, obj, given, submitted_by, submitted_by, note, linked, reads, shares, plan, rid)
    task_id = task if waits else None
    if waits and not task:
        task_id = T.new_id("rv")
        conn.execute(T.review_tasks.insert().values(
            id=task_id, workspace_id=ws, kind="action_run", status="open", title=f"{d.title}: {obj.title}"[:400],
            fingerprint=f"action:{rid}", created_at=T.now(), payload=jsonable({
                "run_id": rid, "action": d.name, "title": d.title, "object_id": obj.id, "parameters": asked,
                "edits": _shown_edits(d), "submitted_by": submitted_by, "linked": _ids(linked), "creates": creation.names(conn, ws, d),
                **({"changes": plan} if plan else {}),
                **({"fits": there} if creation.may_change(d) else {}),
                "via": via, "note": note, **({"worked_out": written, "labels": {k.name: k.label or k.name for k in d.lookups}} if written else {}),
                **(rule or {}), "reads": [*(rule or {}).get("reads", []), *_reads(conn, ws, d), *reads]})))
    values = {"id": rid, "workspace_id": ws, "action_type_id": row.id, "action_name": d.name, "action_version": row.version,
              "object_id": obj.id or _about(effects), "parameters": asked, "status": "waiting" if waits else "applied",
              "submitted_by": submitted_by[:320], "submitted_by_id": user["id"] if user else None,
              "via": via, "decided_by": None, "review_task_id": task_id,
              "effects": jsonable(effects), "note": note, "idempotency_key": idempotency_key,
              "created_at": T.now(), "decided_at": None if waits else T.now()}
    conn.execute(T.action_runs.insert().values(**values))
    if not waits:
        W.run_changed(conn, ws, rid, "action.applied")
        NT.applied(conn, ws, d, values, given, submitted_by, user["id"] if user else None)
    elif not task:
        NT.waiting(conn, ws, d, f"{d.title}: {obj.title}", rid, obj.id, submitted_by, user["id"] if user else None)
    return run_view(values)


def _created(effects: list[dict]) -> str | None:
    return next((e["object_id"] for e in effects if e["op"] == "create_object"), None)


def _about(effects: list[dict]) -> str | None:
    """The record that an action which starts from nothing has made or changed, if it is applied. Its first effect is
    always about that one."""
    return _created(effects) or (effects[0].get("object_id") or effects[0]["source_id"] if effects else None)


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
        attached.let_go(conn, run["id"])
        NT.decided(conn, ws, run, task["title"], False, user["email"], user["id"])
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
    given = run["parameters"]
    if d.starts_from == "nothing":
        obj, given, _ = _new_record(conn, ws, d, given)
    else:
        obj = _object(conn, ws, run["object_id"])
    own = _for_object(conn, ws, d, obj.object_type_id)
    if own is not d and _shown_edits(own) != task["payload"].get("edits"):
        raise ActionError("The interface was changed after this was submitted, so it would now change another property. "
                          "Reject it and submit it again", 409)
    d = own
    creation.lock_types(conn, d)
    who = who_asks(conn, ws, run["submitted_by"], run["submitted_by_id"])
    params = _clean_parameters(conn, ws, d, given, obj, who)
    given, _, reads = _lookups(conn, ws, d, obj, params, task["payload"].get("worked_out", {}))
    _run_checks(d, obj, given, who)
    linked = _linked(conn, ws, d, obj.id, params)
    if _ids(linked) != task["payload"].get("linked", []):
        raise ActionError("The linked records are not the same ones as when this was submitted. "
                          "Reject it and submit it again", 409)
    shares = _shares(conn, ws, d, obj, given, linked, task["payload"].get("worked_out", {}))
    if creation.may_change(d) and [r and r.id for r in creation.check(conn, ws, d, params, obj.id)] != task["payload"].get("fits"):
        raise ActionError(creation.MOVED + " Reject it and submit it again", 409)
    from . import by_function  # it builds on this module
    plan, behind = by_function.work_out(conn, ws, d, obj, given, task["payload"].get("worked_out", {}))
    reads = [*reads, *behind]
    note = run["note"]
    if run["via"] == "rule":
        from .automations import still_matches  # it builds on this module
        if not still_matches(conn, ws, task["payload"], obj.id):
            raise ActionError("It no longer matches the rule that asked for it, so it cannot be approved", 409)
        note = ""  # an object's history has no record of what the rule read, so the reason stays on the request
    effects = _apply(conn, ws, d, obj, given, run["submitted_by"], user["email"], note, linked, reads, shares, plan, run["id"])
    made = {"status": "applied", "effects": jsonable(effects), "object_id": obj.id or _about(effects)}
    conn.execute(T.action_runs.update().where(T.action_runs.c.id == run["id"]).values(**made, decided_by=user["id"], decided_at=T.now()))
    W.run_changed(conn, ws, run["id"], "action.applied")
    NT.decided(conn, ws, {**run, **made}, task["title"], True, user["email"], user["id"])
    NT.applied(conn, ws, d, {**run, **made}, given, run["submitted_by"], user["id"])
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


def chosen(conn: Connection, ws: str, given: list[dict | None]) -> list[dict[str, str]]:
    """For each set of inputs, the titles of the records chosen in it, by id. A page then never has to show an id."""
    ids = [{v for v in lists.flat((p or {}).values()) if isinstance(v, str) and v.startswith("obj_")} for p in given]
    wanted = set().union(*ids)
    titles = {r.id: r.title for r in conn.execute(sa.select(T.objects.c.id, T.objects.c.title).where(
        T.objects.c.workspace_id == ws, T.objects.c.id.in_(wanted)))} if wanted else {}
    return [{i: titles[i] for i in some if i in titles} for some in ids]


def list_runs(conn: Connection, ws: str, view: View, object_id: str | None = None) -> list[dict]:
    if not object_id:
        return seen_runs(conn, ws, view)
    # the runs on it, and those on another record that changed it too
    return seen_runs(conn, ws, view, sa.or_(T.action_runs.c.object_id == object_id, sa.cast(
        T.action_runs.c.effects, sa.Text).contains(f'"object_id": "{object_id}"', autoescape=True)))


def seen_runs(conn: Connection, ws: str, view: View, *where: Any, limit: int = 100) -> list[dict]:
    """The latest runs that the reader may see."""
    q = sa.select(T.action_runs, T.objects.c.title.label("object_title"), T.objects.c.object_type_id,
                  T.action_types.c.definition, T.review_tasks.c.payload).select_from(
        T.action_runs.outerjoin(T.objects, T.objects.c.id == T.action_runs.c.object_id)
        .outerjoin(T.action_types, T.action_types.c.id == T.action_runs.c.action_type_id)
        .outerjoin(T.review_tasks, T.review_tasks.c.id == T.action_runs.c.review_task_id)).where(
        T.action_runs.c.workspace_id == ws, *where)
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
    return [{**r, "names": n} for r, n in zip(out, chosen(conn, ws, [r["parameters"] for r in out]))]
