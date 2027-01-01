"""One action on every object that Explore found.

Each object gets its own run, so its history and its undo are those of any action. The runs share a name (``together``),
one request for approval, and an undo of all of them. Either all of them are changed or none is.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.engine import Connection

from . import actions as AX
from . import conditions as C
from . import db as T
from . import explore as E
from . import notices as NT
from .actions import ActionDefinition, ActionError, DeleteEdit, SetEdit, _Strict
from .auth import ROLES
from .pipeline import jsonable
from .visibility import HIDDEN, View

MAX_MANY = 200  # so a person can still read the whole list


class Many(_Strict):
    explored: E.Exploration
    parameters: dict[str, Any] = Field(default_factory=dict, max_length=20)
    note: str = Field(default="", max_length=500)


class RunMany(Many):
    shown: str = Field(min_length=64, max_length=64)  # from ``plan``: what the person agreed to
    together: str = Field(pattern=r"^[A-Za-z0-9-]{8,60}$")  # chosen by the caller; sending it again changes nothing twice


class Together(_Strict):
    together: str = Field(pattern=r"^[A-Za-z0-9-]{8,60}$")


def _key(together: str, oid: str = "") -> str:
    return f"{AX.MANY_KEY}{together}:{oid}"


def _of(ws: str, together: str) -> sa.ColumnElement[bool]:
    r = T.action_runs.c
    return sa.and_(r.workspace_id == ws, r.idempotency_key.startswith(_key(together), autoescape=True))


def _value(e: SetEdit, params: dict, who: str) -> Any:
    if e.parameter:
        return params[e.parameter]
    if e.special:
        return T.now().date().isoformat() if e.special == "today" else who
    return e.value


def _plan(conn: Connection, ws: str, name: str, m: Many, view: View, user: dict, role: str) -> tuple[ActionDefinition, dict, dict]:
    """The action as it is for these objects, its inputs, and what it would do to each of them."""
    row = conn.execute(sa.select(T.action_types).where(
        T.action_types.c.workspace_id == ws, T.action_types.c.name == name, T.action_types.c.status == "active")).first()
    if row is None or name in view.actions:
        raise ActionError(f"There is no action named {name!r}", 404)
    d = ActionDefinition.model_validate(row.definition)
    if ROLES[role] < ROLES[d.required_role]:
        raise ActionError(f"This action needs the {d.required_role} role", 403)
    if not all(isinstance(e, SetEdit | DeleteEdit) for e in d.edits):
        raise ActionError("This action also links, creates or changes other records, so it runs on one object at a time")
    if d.lookups:
        raise ActionError("This action looks something up with a saved query, so it runs on one object at a time")
    if any(p.type == "file" for p in d.parameters):
        raise ActionError("This action takes a file, which belongs to one record, so it runs on one object at a time")
    about, found = E._find(conn, ws, m.explored, view)
    if about.is_interface:
        raise ActionError(f"{about.name} is an interface. Choose one object type first")
    if len(found) > MAX_MANY:
        raise ActionError(f"These are {len(found):,} objects. One action can change {MAX_MANY} at a time. Add a filter first")
    d = AX._for_object(conn, ws, d, about.id)
    if not view.allows_run(about.id, {}, d.model_dump(mode="json")):
        raise ActionError(HIDDEN, 403)
    if C.varies(row.definition):
        raise ActionError("What this action asks for depends on the object, so it runs on one object at a time")
    who = AX.who_asks(conn, ws, user["email"], user["id"])
    params = AX._clean_parameters(conn, ws, d, m.parameters, None, who)
    sets = [(e, jsonable(_value(e, params, user["email"]))) for e in d.edits
            if isinstance(e, SetEdit) and (not e.parameter or e.parameter in params)]
    deletes = any(isinstance(e, DeleteEdit) for e in d.edits)
    if not sets and not deletes:
        raise ActionError("Nothing to change: the inputs are blank")
    will, skipped = [], []
    for o, _ in found:
        now = o.properties or {}
        try:
            AX._run_checks(d, o, params, who)
            if not deletes and all(now.get(e.property) == v for e, v in sets):
                raise ActionError("It already has these values")
        except ActionError as exc:
            skipped.append({"id": o.id, "title": o.title, "why": str(exc)})
            continue
        will.append({"id": o.id, "title": o.title, "now": [jsonable(now.get(e.property)) for e, _ in sets]})
    # Only what would change: an object that is left out, for whatever reason, is not agreed to either way.
    said = json.dumps([row.id, row.version, params, sorted((w["id"], w["now"]) for w in will)], sort_keys=True, default=str)
    return d, params, {"total": len(found), "sets": [{"property": e.property, "value": v} for e, v in sets], "deletes": deletes, "will": will,
                       "skipped": skipped, "requires_approval": d.requires_approval, "shown": hashlib.sha256(said.encode()).hexdigest()}


def plan(conn: Connection, ws: str, name: str, m: Many, view: View, user: dict, role: str) -> dict:
    return _plan(conn, ws, name, m, view, user, role)[2]


def run(conn: Connection, ws: str, name: str, m: RunMany, view: View, user: dict, role: str) -> dict:
    r = T.action_runs.c
    before = conn.execute(sa.select(r.status, r.submitted_by_id, r.action_name, r.review_task_id).where(_of(ws, m.together))).all()
    if before:
        if any((b.submitted_by_id, b.action_name) != (user["id"], name) for b in before):
            raise ActionError("This name was already used for a different request", 409)
        return {"objects": len(before), "waiting": bool(before[0].review_task_id), "repeated": True}
    d, params, p = _plan(conn, ws, name, m, view, user, role)
    if p["shown"] != m.shown:
        raise ActionError("The objects are not the ones you were shown, or have changed since. Check the new list and send it again", 409)
    if not p["will"]:
        raise ActionError("None of these objects would change", 409)
    task = T.new_id("rv") if d.requires_approval else None
    ids = sorted(w["id"] for w in p["will"])  # always in this order, so two people cannot block each other
    runs = [_each(conn, ws, oid, lambda oid=oid: AX.submit(
        conn, ws, name, oid, m.parameters, submitted_by=user["email"], user=user, role=role, view=view, note=m.note,
        idempotency_key=_key(m.together, oid), task=task))["id"] for oid in ids]
    if task:
        conn.execute(T.review_tasks.insert().values(
            id=task, workspace_id=ws, kind="action_run", status="open", title=f"{d.title}: {len(ids)} objects"[:400],
            fingerprint=f"action:{task}", created_at=T.now(), payload=jsonable({
                "runs": runs, "action": d.name, "title": d.title, "object_id": ids[0], "object_ids": ids, "parameters": params,
                "edits": AX._shown_edits(d), "submitted_by": user["email"], "via": "app", "note": m.note, "reads": AX._reads(conn, ws, d)})))
        NT.waiting(conn, ws, d, f"{d.title}: {len(ids)} objects", runs[0], ids[0], user["email"], user["id"])
    return {"objects": len(ids), "waiting": bool(task), "repeated": False}


def _each(conn: Connection, ws: str, oid: str, do: Any) -> dict:
    """``do``, and if it is refused, which object is the reason."""
    try:
        return do()
    except ActionError as exc:
        title = conn.execute(sa.select(T.objects.c.title).where(T.objects.c.workspace_id == ws, T.objects.c.id == oid)).scalar()
        raise ActionError(f"Nothing was changed, because of {title or 'an object that is gone'}: {exc}", exc.status) from exc


def decide(conn: Connection, ws: str, task: dict, approve: bool, user: dict, role: str) -> dict:
    p = task["payload"]
    r = T.action_runs.c
    of = {x.id: x.object_id for x in conn.execute(sa.select(r.id, r.object_id).where(r.workspace_id == ws, r.id.in_(p["runs"])))}
    for rid in p["runs"]:
        _each(conn, ws, of[rid], lambda rid=rid: AX.decide(conn, ws, {**task, "payload": {
            **{k: v for k, v in p.items() if k != "runs"}, "run_id": rid}}, approve, user, role))
    return {"applied": approve, "objects": len(p["runs"])}


def undo(conn: Connection, ws: str, together: str, view: View, user: dict, role: str) -> dict:
    """Undo the runs that are still applied. If one of them cannot be undone, none is."""
    r = T.action_runs.c
    runs = conn.execute(sa.select(r.id, r.object_id).where(_of(ws, together), r.status == "applied").order_by(r.object_id)).all()
    if not runs:
        raise ActionError("None of these can be undone any more", 409)

    def one(rid: str) -> dict:
        done = AX.undo_run(conn, ws, rid, user, role)
        if not view.allows_effects(conn, done):
            raise ActionError(HIDDEN, 403)
        return done
    for x in runs:
        _each(conn, ws, x.object_id, lambda rid=x.id: one(rid))
    return {"objects": len(runs)}
