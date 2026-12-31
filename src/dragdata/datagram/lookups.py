"""One value that is found while an action runs: what a saved query works out, such as what a customer still owes, a
property of a record that the person chose, such as the price of a product, or what a formula makes of values that are
there, such as that price times the quantity filled in. One can use what those above it found.

A check can then refuse the action, or an edit can write the value. It is the same idea as a function behind an action
in Foundry, with SQL for the function. Both are always read as a viewer who holds no security label: what is found is
shown to people and written on objects, so it may not come from something that is hidden from anyone.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import TYPE_CHECKING, Any

from sqlalchemy.engine import Connection

from . import actions as AX
from . import code_functions as CF
from . import db as T
from . import formulas as F
from . import saved_sql as SQ
from . import sql as Q
from .actions import ActionDefinition, ActionError, Lookup, LookupInput, Scalar
from .visibility import View

if TYPE_CHECKING:
    from .interfaces import Target

SECONDS = 2.0  # each, to read and to run: the object is locked meanwhile


class Given(dict[str, Any]):
    """The inputs of an action with what its lookups found. ``of`` says for each lookup from which types of record that comes, also when it
    found nothing. None stands for a type that cannot be told."""

    def __init__(self, values: dict[str, Any], of: dict[str, set[str | None]]):
        super().__init__(values)
        self.of = of


def _query(conn: Connection, ws: str, k: Lookup, view: View) -> dict:
    try:
        return SQ.found(conn, ws, view, k.query or "")
    except ActionError as exc:
        raise ActionError(f"The saved query for {_called(k)} is gone, no longer works, or uses something that is hidden from "
                          "some members", 409) from exc


def _called(k: Lookup) -> str:
    return k.label or k.name.replace("_", " ")


def check(conn: Connection, ws: str, d: ActionDefinition, about: Target) -> None:
    """Refuse a definition whose lookups could never work, while the owner can still correct it."""
    view, known = View.load(conn, ws), {p["name"] for p in about.properties}
    CF.hold(conn, ws, [k.formula for k in d.lookups if k.formula])
    own = CF.own(conn, ws)
    for k in d.lookups:
        for i in k.inputs:
            if i.property and i.property not in known:
                raise ActionError(f"A lookup reads {i.property!r}, which is not a property of {about.name}")
        if k.function:
            continue  # ``by_function`` looks at it
        if k.formula:
            _check_formula(d, k, about, view, own)
            continue
        if k.chosen:
            _check_chosen(conn, ws, d, k, view)
            continue
        s = _query(conn, ws, k, view)
        asks = {i["name"]: SQ.Input(**i) for i in s["inputs"]}
        if unknown := next((i.name for i in k.inputs if i.name not in asks), None):
            raise ActionError(f"The saved query {s['name']} has no input {unknown}")
        if missing := next((n for n, i in asks.items() if i.default is None and n not in {x.name for x in k.inputs}), None):
            raise ActionError(f"Say what fills in {missing} of the saved query {s['name']}")
        for i in k.inputs:
            if i.value is not None:
                SQ.values([asks[i.name]], {i.name: i.value})
        with Q.Sandbox(Q.tables(conn, ws, view)) as box:
            if (n := box.width(s["query"])) != 1:
                raise ActionError(f"The saved query {s['name']} gives {n} columns. For an action it has to give one value")


def _check_chosen(conn: Connection, ws: str, d: ActionDefinition, k: Lookup, view: View) -> None:
    from . import interfaces as I  # it builds on ``actions``
    other = I.target(conn, ws, next(p.object_type_id for p in d.parameters if p.name == k.chosen) or "")
    prop = k.property or ""
    if other is None or prop not in {p["name"] for p in other.properties}:
        raise ActionError(f"{prop!r} is not a property of {other.name if other else 'that type'}")
    if other.hides(view, prop):
        raise ActionError(f"{prop} of {other.name} is hidden from some members, so an action cannot copy or check it")


_KINDS = {"number": F.NUMBER, "date": F.DATE, "boolean": F.YESNO}  # an input or a lookup, as a formula sees it


def _kinds(d: ActionDefinition, k: Lookup, properties: dict[str, str], wants: Mapping[str, str] | None = None) -> dict[str, str]:
    """What kind of value each name in the formula of ``k`` stands for. ``properties`` holds the kinds of the object's own, and
    ``wants`` those that a function asks for: a fixed value is stored as text, also where it is a day."""
    asked: dict[str, str] = {x.name: str(x.type) for x in (*d.parameters, *d.lookups)}

    def kind(i: LookupInput) -> str:
        if i.property:
            return properties.get(i.property, F.TEXT)
        if i.value is not None:
            if wants and wants.get(i.name) == F.DATE and isinstance(i.value, str) and F._typed(F.DATE, i.value) is not None:
                return F.DATE
            return F.YESNO if isinstance(i.value, bool) else F.NUMBER if isinstance(i.value, int | float) else F.TEXT
        return F.DATE if i.special == "today" else F.TEXT if i.special else _KINDS.get(asked[i.parameter or i.lookup or ""], F.TEXT)
    return {i.name: kind(i) for i in k.inputs}


def _properties(about: Target) -> dict[str, str]:
    return {p["name"]: F.kind_of(p) for p in about.properties}


def _check_formula(d: ActionDefinition, k: Lookup, about: Target, view: View, own: F.Own) -> None:
    if hidden := next((i.property for i in k.inputs if i.property and about.hides(view, i.property)), None):
        raise ActionError(f"{hidden} is hidden from some members, so an action cannot work something out with it")
    if thing := next((i.name for i in k.inputs if i.parameter and next(p.type for p in d.parameters if p.name == i.parameter) == "object"), None):
        raise ActionError(f"{thing} is a record. Look up one of its properties first, and use that in the formula")
    try:
        gives, _ = F.expression(k.formula or "", _kinds(d, k, _properties(about)), own)
    except ActionError as exc:
        raise ActionError(f"The formula of {_called(k)}: {exc}") from exc
    if gives != _KINDS.get(k.type, F.TEXT):
        raise ActionError(f"The formula of {_called(k)} gives a {gives}, and it is said to be a {k.type}"
                          + (". Use if(..., \"yes\", \"no\") for a text" if gives == F.YESNO else ""))
    if idle := {i.name for i in k.inputs} - F.names_in(k.formula or ""):
        raise ActionError(f"The formula of {_called(k)} does not use {min(idle)!r}")


def _of_formula(conn: Connection, ws: str, d: ActionDefinition, k: Lookup, obj: Any, params: dict, view: View, own: F.Own) -> tuple[Any, list[tuple[str, str]]]:
    """What the formula gives, and the [type, property] pairs behind it. Without a value for a name it needs it is blank."""
    from . import interfaces as I  # it builds on ``actions``
    read = [(obj.object_type_id, i.property) for i in k.inputs if i.property]
    about = I.target(conn, ws, obj.object_type_id) if read else None
    _, work = F.expression(k.formula or "", _kinds(d, k, _properties(about) if about else {}), own)
    return work(_given(k, {}, obj, params, view) or {}, T.now().date()), read


def _of_chosen(conn: Connection, ws: str, d: ActionDefinition, k: Lookup, params: dict, view: View) -> tuple[Any, list[tuple[str, str]]]:
    """The property of the record that was chosen, and the [type, property] it was read from."""
    if k.chosen not in params:
        return None, []
    from . import interfaces as I  # it builds on ``actions``
    record = AX._object(conn, ws, params[k.chosen])
    prop: str | None = k.property
    ident = next(p.object_type_id for p in d.parameters if p.name == k.chosen) or ""
    if ident != record.object_type_id:  # an interface: each type has its own name for it
        other = I.target(conn, ws, ident)
        prop = ((other.maps.get(record.object_type_id) if other else None) or {}).get(prop or "")
    if prop is None:
        return None, []
    if view.hides(record.object_type_id, prop):
        raise ActionError(f"{_called(k)} is hidden from some members, so an action cannot use it", 409)
    v = (record.properties or {}).get(prop)
    if v is not None and not isinstance(v, str | bool | int | float):
        raise ActionError(f"{_called(k)} is a list, and an action needs one value", 409)
    return v, [(record.object_type_id, prop)]


def _given(k: Lookup, asks: dict[str, SQ.Input], obj: Any, params: dict, view: View) -> dict[str, Scalar] | None:
    """The inputs of the query or formula, or None when one that a query needs is blank. ``params`` also holds what was found so far."""
    out: dict[str, Scalar] = {}
    for i in k.inputs:
        if i.property and view.hides(obj.object_type_id, i.property):
            raise ActionError(f"{_called(k)} is looked up with a property that is hidden from some members", 409)
        v = (obj.id if i.special == "object_id" else T.now().date().isoformat() if i.special else
             (obj.properties or {}).get(i.property) if i.property else params.get(i.parameter or i.lookup or "") if i.parameter or i.lookup else i.value)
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
            raise ActionError(f"{_called(k)} should be a number, and it is something else", 409)
        return AX._plain(n)
    if k.type == "date":
        try:
            return date.fromisoformat(str(v)[:10]).isoformat()
        except ValueError as exc:
            raise ActionError(f"{_called(k)} should be a day, and it is something else", 409) from exc
    if len(str(v)) > 2_000:
        raise ActionError(f"{_called(k)} is longer than 2,000 characters", 409)
    return str(v)


def work_out(conn: Connection, ws: str, d: ActionDefinition, obj: Any, params: dict, lock: bool = True) -> tuple[dict[str, Any], list[list[str]], Given]:
    """What each lookup finds for this object, without the blank ones, every [type, property] that was read for it, and ``params`` with these.
    ``lock``: as for ``by_function.work_out``, and only for functions."""
    view = View.load(conn, ws)
    own = CF.own(conn, ws) if any(k.formula for k in d.lookups) else {}
    out: dict[str, Any] = {}
    behind: set[tuple[str, str]] = set()
    of: dict[str, set[str | None]] = {}
    for k in d.lookups:
        of[k.name] = {t for i in k.inputs if i.lookup for t in of[i.lookup]} | {obj.object_type_id for i in k.inputs if i.property or i.special == "object_id"}
        if k.function:
            from . import by_function  # it builds on this module
            v, read, types = by_function.value(conn, ws, d, k, obj, Given({**params, **out}, of), lock)
            behind.update(read)
            of[k.name] |= types
            if v not in (None, ""):
                out[k.name] = _typed(k, v)
            continue
        if k.chosen or k.formula:
            v, read = _of_chosen(conn, ws, d, k, params, view) if k.chosen else _of_formula(conn, ws, d, k, obj, {**params, **out}, view, own)
            behind.update(read)
            of[k.name] |= {t for t, _ in read}
            if v not in (None, ""):
                out[k.name] = _typed(k, v)
            continue
        s = _query(conn, ws, k, view)
        asks = {i["name"]: SQ.Input(**i) for i in s["inputs"]}
        given = _given(k, asks, obj, {**params, **out}, view)
        if given is None:
            continue
        try:
            with Q.Question(conn, ws, s["query"], view, SQ.values(list(asks.values()), given), SECONDS) as question:
                found = question.answer(rows=1)
                behind |= SQ.behind(question, question.used)
                of[k.name] |= SQ.types(question, question.used)
        except ActionError as exc:
            raise ActionError(f"{_called(k)} could not be looked up. {exc}", 409) from exc
        if found["more"] or len(found["columns"]) != 1:
            raise ActionError(f"{_called(k)} should be one value, and the saved query gave more", 409)
        if found["rows"] and found["rows"][0][0] not in (None, ""):
            out[k.name] = _typed(k, found["rows"][0][0])
    return out, [list(p) for p in sorted(behind)], Given({**params, **out}, of)


def shown(conn: Connection, ws: str, name: str, object_id: str | None, parameters: dict, view: View, who: dict) -> dict:
    """The values for the person about to run the action, and why it would be refused, if so."""
    d, obj, params = AX.about_to_run(conn, ws, name, object_id, parameters, view, who)
    found, _, given = work_out(conn, ws, d, obj, params, lock=False)
    refused, shares, plan = None, {}, []
    try:
        AX._run_checks(d, obj, given, who)
        shares = AX._shares(conn, ws, d, obj, given, AX._linked(conn, ws, d, obj.id, params, lock=False)) if obj.id else {}
        from . import by_function as BF  # it builds on this module
        plan, _ = BF.work_out(conn, ws, d, obj, given, None, lock=False)
    except ActionError as exc:
        refused = str(exc)
    written = d.set_from_lookups()
    return {"items": [{"name": k.name, "label": _called(k), "value": AX.exact(found.get(k.name)), "written": k.name in written}
                      for k in d.lookups], "refused": refused,
            **({"shares": {k: {i: AX.exact(v) for i, v in part.items()} for k, part in shares.items()}} if shares else {}),
            **({"changes": BF.shown(plan), "code": BF.digest(plan)} if plan else {})}
