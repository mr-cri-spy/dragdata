"""The form of an action, as it is for one object and one person: what each input starts with, which inputs are asked for,
and which records can be chosen.

The page only shows what this module says. The rules themselves hold when the action runs and again on approval, for the
API and for agents too: ``actions._clean_parameters`` applies them.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import actions as AX
from . import conditions as C
from . import db as T
from . import graphops as G
from . import search as S
from .actions import ActionDefinition, ActionError, Parameter
from .visibility import HIDDEN, View

FOUND = 20  # records offered at once
READ = 20_000  # read at most to find them, best match first
HID = "is hidden from some members, so it cannot decide what can be chosen"


# --------------------------------------------------------------------------- which records fit
class _Fitting:
    """Whether a record can be chosen for ``p``. An interface has its own name for each property, so types are asked once."""

    def __init__(self, conn: Connection, ws: str, p: Parameter):
        from . import interfaces as I  # it builds on ``actions``
        self.p, self.view, self.about = p, View.load(conn, ws), I.target(conn, ws, p.object_type_id or "")

    def own(self, type_id: str, prop: str) -> str | None:
        """What ``prop`` is called on records of this type."""
        if type_id == self.p.object_type_id:
            return prop
        return ((self.about.maps.get(type_id) if self.about else None) or {}).get(prop)

    def fits(self, record: Any, props: dict, given: dict) -> bool:
        """``props`` are those of the action's object, and ``given`` the inputs above this one."""
        for c in self.p.only:
            name = self.own(record.object_type_id, c.property)
            if self.view.hides(record.object_type_id, name):
                raise ActionError(f"{c.property} {HID}", 409)
            if not c.holds_for((record.properties or {}).get(name) if name else None, props, given):
                return False
        return True


def refuse_unfit(conn: Connection, ws: str, p: Parameter, record: Any, props: dict, given: dict) -> None:
    if not _Fitting(conn, ws, p).fits(record, props, given):
        raise ActionError(f"{record.title} cannot be chosen for {p.label or p.name}", 409)


def check(conn: Connection, ws: str, d: ActionDefinition) -> None:
    """Refuse a definition that decides with a property that is not there, or that some members may not see."""
    from . import interfaces as I  # it builds on ``actions``
    view = View.load(conn, ws)
    for ident, prop in C.reads_chosen(d.model_dump(exclude_none=True)):
        about = I.target(conn, ws, ident)
        if about is None or prop not in {x["name"] for x in about.properties}:
            raise ActionError(f"{prop!r} is not a property of {about.name if about else 'that type'}")
        if about.hides(view, prop):
            raise ActionError(f"{prop} of {about.name} {HID}")


# --------------------------------------------------------------------------- what the page shows
def _opened(conn: Connection, ws: str, name: str, object_id: str | None, view: View) -> tuple[ActionDefinition, Any]:
    """The action and its object. Without an object, for one that starts from nothing or is run on many at once, what
    depends on the object is blank."""
    a = T.action_types.c
    row = conn.execute(sa.select(a.definition).where(a.workspace_id == ws, a.name == name, a.status == "active")).first()
    if row is None:
        raise ActionError(f"There is no action named {name!r}", 404)
    d = ActionDefinition.model_validate(row.definition)
    obj: Any = SimpleNamespace(id=None, object_type_id=d.object_type_id, properties={})
    if object_id is not None:
        o = T.objects.c
        obj = conn.execute(sa.select(T.objects).where(o.workspace_id == ws, o.id == object_id, o.status == "active")).first()
        if obj is None:
            raise ActionError("Object not found in this workspace, or it has been merged", 404)
        d = AX._for_object(conn, ws, d, obj.object_type_id)
    if not view.allows_run(obj.object_type_id, {}, d.model_dump(mode="json")):
        raise ActionError(HIDDEN, 403)
    return d, obj


def _asked(d: ActionDefinition, props: dict, parameters: dict, who: dict) -> dict[str, Any]:
    """The inputs that are asked for, in order, with what is filled in. One that is not asked for counts as blank."""
    out: dict[str, Any] = {}
    for p in d.parameters:
        if all(c.holds(props, out, who) for c in p.asked_if):
            out[p.name] = _held(p, parameters.get(p.name))
    return out


def _held(p: Parameter, v: Any) -> Any:
    """What was filled in, as the action itself would read it: a date can be written in more than one way. What the input
    cannot hold stays as it is, and is refused when the action runs."""
    if v is None or p.type == "object":
        return v
    try:
        return AX.clean(p, v)
    except ActionError:
        return v


def _start(p: Parameter, props: dict, who: dict) -> Any:
    """What the input starts with. None when that is blank, or is nothing the input can hold."""
    if p.start is None:
        return None
    s = p.start
    v = props.get(s.property) if s.property else T.now().date().isoformat() if s.special == "today" else who.get("email") if s.special else s.value
    if v in (None, ""):
        return None
    if s.property and p.type in ("text", "choice", "date") and isinstance(v, int | float) and not isinstance(v, bool):
        v = str(v)
    try:
        return AX.clean(p, v)
    except ActionError:
        return None


def _exact(v: Any) -> Any:
    """A whole number that a browser cannot hold, as text, so that the page sends back the same digits."""
    return str(v) if isinstance(v, int) and abs(v) > 2 ** 53 - 1 else v


def shown(conn: Connection, ws: str, name: str, object_id: str | None, parameters: dict, view: View, who: dict) -> dict:
    """Which inputs to ask for, with ``parameters`` filled in so far, and what each input starts with. Changes nothing."""
    d, obj = _opened(conn, ws, name, object_id, view)
    props = obj.properties or {}
    starts = {p.name: _start(p, props, who) for p in d.parameters}
    return {"asked": list(_asked(d, props, parameters, who)), "start": {k: _exact(v) for k, v in starts.items() if v is not None}}


def choices(conn: Connection, ws: str, name: str, object_id: str | None, parameters: dict, parameter: str, q: str,
            view: View, who: dict) -> dict:
    """The records that match ``q`` and can be chosen for one input. ``more`` when there may be others: search for them."""
    d, obj = _opened(conn, ws, name, object_id, view)
    p = next((p for p in d.parameters if p.name == parameter and p.type == "object"), None)
    if p is None:
        raise ActionError(f"This action has no record to choose in {parameter!r}", 404)
    props, o = obj.properties or {}, T.objects.c
    given = _asked(d, props, parameters, who)
    find = sa.select(T.objects).where(o.workspace_id == ws, o.status == "active")
    order: list = [o.title, o.id]
    if p.object_type_id:
        find = find.where(o.object_type_id.in_(AX._types_of(conn, ws, p.object_type_id) or []))
    if obj.id:
        find = find.where(o.id != obj.id)
    if q.strip():
        match, order = S.objects(conn, ws, q, view)
        find = find.where(match)
    fitting, types = _Fitting(conn, ws, p), G._type_map(conn, ws)
    out: list[dict] = []
    read = 0
    with conn.execution_options(yield_per=500).execute(find.order_by(*order).limit(READ)) as rows:
        for r in rows:
            read += 1
            if fitting.fits(r, props, given):
                if len(out) == FOUND:
                    return {"items": out, "more": True}
                out.append(G.node_view(r, types))
    return {"items": out, "more": read == READ}
