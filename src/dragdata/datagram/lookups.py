"""One value that a saved query works out while an action runs, such as what a customer still owes.

A check can then refuse the action, or an edit can write the value. It is the same idea as a function behind an action
in Foundry, with SQL for the function. The query is always asked as a viewer who holds no security label: what it finds is
shown to people and written on objects, so it may not come from something that is hidden from anyone.
"""
from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import actions as AX
from . import db as T
from . import saved_sql as SQ
from . import sql as Q
from .actions import ActionDefinition, ActionError, Lookup, Scalar
from .visibility import View

if TYPE_CHECKING:
    from .interfaces import Target

SECONDS = 2.0  # each, to read and to run: the object is locked meanwhile


def _query(conn: Connection, ws: str, k: Lookup, view: View) -> dict:
    try:
        return SQ.found(conn, ws, view, k.query)
    except ActionError as exc:
        raise ActionError(f"The saved query for {_called(k)} is gone, no longer works, or uses something that is hidden from "
                          "some members", 409) from exc


def _called(k: Lookup) -> str:
    return k.label or k.name.replace("_", " ")


def check(conn: Connection, ws: str, d: ActionDefinition, about: Target) -> None:
    """Refuse a definition whose lookups could never work, while the owner can still correct it."""
    view, known = View.load(conn, ws), {p["name"] for p in about.properties}
    for k in d.lookups:
        s = _query(conn, ws, k, view)
        asks = {i["name"]: SQ.Input(**i) for i in s["inputs"]}
        if unknown := next((i.name for i in k.inputs if i.name not in asks), None):
            raise ActionError(f"The saved query {s['name']} has no input {unknown}")
        if missing := next((n for n, i in asks.items() if i.default is None and n not in {x.name for x in k.inputs}), None):
            raise ActionError(f"Say what fills in {missing} of the saved query {s['name']}")
        for i in k.inputs:
            if i.property and i.property not in known:
                raise ActionError(f"A lookup reads {i.property!r}, which is not a property of {about.name}")
            if i.value is not None:
                SQ.values([asks[i.name]], {i.name: i.value})
        with Q.Sandbox(Q.tables(conn, ws, view)) as box:
            if (n := box.width(s["query"])) != 1:
                raise ActionError(f"The saved query {s['name']} gives {n} columns. For an action it has to give one value")


def _given(k: Lookup, asks: dict[str, SQ.Input], obj: Any, params: dict, view: View) -> dict[str, Scalar] | None:
    """The inputs of the query, or None when one that it needs is blank."""
    out: dict[str, Scalar] = {}
    for i in k.inputs:
        if i.property and view.hides(obj.object_type_id, i.property):
            raise ActionError(f"{_called(k)} is looked up with a property that is hidden from some members", 409)
        v = (obj.id if i.special == "object_id" else T.now().date().isoformat() if i.special else
             (obj.properties or {}).get(i.property) if i.property else params.get(i.parameter) if i.parameter else i.value)
        if v in (None, ""):
            continue
        if not isinstance(v, str | bool | int | float):
            raise ActionError(f"{_called(k)} cannot be looked up with a value that is a list", 409)
        if i.name in asks and asks[i.name].type == "text" and not isinstance(v, str | bool):
            v = str(v)
        out[i.name] = v
    return None if any(a.default is None and n not in out for n, a in asks.items()) else out


def _typed(k: Lookup, v: Any) -> Any:
    if k.type == "number":
        n = AX._number(v)
        if n is None:
            raise ActionError(f"{_called(k)} should be a number, and the saved query gave something else", 409)
        return AX._plain(n)
    if k.type == "date":
        try:
            return date.fromisoformat(str(v)[:10]).isoformat()
        except ValueError as exc:
            raise ActionError(f"{_called(k)} should be a day, and the saved query gave something else", 409) from exc
    if len(str(v)) > 2_000:
        raise ActionError(f"{_called(k)} is longer than 2,000 characters", 409)
    return str(v)


def work_out(conn: Connection, ws: str, d: ActionDefinition, obj: Any, params: dict) -> tuple[dict[str, Any], list[list[str]]]:
    """What each lookup finds for this object, without the blank ones, and every [type, property] that was read for it."""
    view = View.load(conn, ws)
    out: dict[str, Any] = {}
    behind: set[tuple[str, str]] = set()
    for k in d.lookups:
        s = _query(conn, ws, k, view)
        asks = {i["name"]: SQ.Input(**i) for i in s["inputs"]}
        given = _given(k, asks, obj, params, view)
        if given is None:
            continue
        try:
            with Q.Question(conn, ws, s["query"], view, SQ.values(list(asks.values()), given), SECONDS) as question:
                found = question.answer(rows=1)
                behind |= SQ.behind(question, question.used)
        except ActionError as exc:
            raise ActionError(f"{_called(k)} could not be looked up. {exc}", 409) from exc
        if found["more"] or len(found["columns"]) != 1:
            raise ActionError(f"{_called(k)} should be one value, and the saved query gave more", 409)
        if found["rows"] and found["rows"][0][0] not in (None, ""):
            out[k.name] = _typed(k, found["rows"][0][0])
    return out, [list(p) for p in sorted(behind)]


def shown(conn: Connection, ws: str, name: str, object_id: str, parameters: dict, view: View) -> dict:
    """The values for the person about to run the action, and why it would be refused, if so."""
    a = T.action_types.c
    row = conn.execute(sa.select(a.definition).where(a.workspace_id == ws, a.name == name, a.status == "active")).first()
    obj = conn.execute(sa.select(T.objects).where(T.objects.c.workspace_id == ws, T.objects.c.id == object_id,
                                                  T.objects.c.status == "active")).first()
    if row is None or obj is None:
        raise ActionError("The action or the object was not found", 404)
    d = AX._for_object(conn, ws, ActionDefinition.model_validate(row.definition), obj.object_type_id)
    if not view.allows_run(obj.object_type_id, {}, d.model_dump(mode="json")):
        raise ActionError("This action uses a property that is hidden from you", 403)
    params = AX._clean_parameters(conn, ws, d, parameters)
    found, _ = work_out(conn, ws, d, obj, params)
    refused = None
    try:
        AX._run_checks(d, obj, {**params, **found})
    except ActionError as exc:
        refused = str(exc)
    written = d.set_from_lookups()
    return {"items": [{"name": k.name, "label": _called(k), "value": found.get(k.name), "written": k.name in written}
                      for k in d.lookups], "refused": refused}
