"""A value for each linked record, which a function in code works out over all of them together: a payment spread over the
oldest invoices first, or a discount divided over the lines of an order.

The function gets lists, one value for each record and all in the same order, and gives back such a list. A blank in it
leaves that record as it is. Every value is shown before the action runs, and approved with it. As with ``lookups``, what
the function gets is read as a viewer who holds no security label: the result is written where others can see it.
"""
from __future__ import annotations

from typing import Any

from sqlalchemy.engine import Connection

from . import actions as AX
from . import code_functions as CF
from . import db as T
from . import formulas as F
from . import graphops as G
from . import lookups as LU
from .actions import ActionDefinition, ActionError, Each, LinkedEdit, Lookup
from .pipeline import jsonable
from .visibility import View

LIST = CF.P.list_of("")


def _theirs(conn: Connection, ws: str, type_id: str | None) -> dict[str, str]:
    return {p["name"]: F.kind_of(p) for p in G._type_map(conn, ws)[type_id or ""]["properties"]}


def _own(each: Each) -> Lookup:
    """The inputs that are about the object or the person, in the form that ``lookups`` reads."""
    return Lookup.model_construct(name=each.function, label="", inputs=[i for i in each.inputs if not i.linked])


def check(conn: Connection, ws: str, d: ActionDefinition) -> None:
    """Refuse a function that could never fill in these records, while the owner can still correct it."""
    CF.hold_all(conn, ws)
    ready, view = CF.ready(conn, ws), View.load(conn, ws)
    mine = _theirs(conn, ws, d.object_type_id)
    for e in d.edits:
        if not isinstance(e, LinkedEdit) or e.each is None:
            continue
        each, theirs = e.each, _theirs(conn, ws, e.object_type_id)
        f = ready.get(each.function)
        if f is None:
            raise ActionError(f"There is no function {each.function!r}")
        if not f.gives.startswith(LIST):
            raise ActionError(f"{f.use} gives a {f.gives}. To fill in linked records it has to give a list, as in -> list[number]")
        if f.gives != CF.P.list_of(theirs[e.property]):
            raise ActionError(f"{f.use} gives a {f.gives}, and {e.property} is a {theirs[e.property]}")
        wanted = {name: kind for name, kind, _ in f.inputs}
        given = {i.name for i in each.inputs}
        if given != wanted.keys():
            odd = min(given ^ wanted.keys())
            raise ActionError(f"Say what fills in {odd} of {f.use}" if odd in wanted else f"{f.use} has no input {odd}")
        if not any(i.linked for i in each.inputs):
            raise ActionError(f"Hand {f.use} at least one property of the linked records, so that it knows how many there are")
        if gone := next((i.property for i in each.inputs if i.property and i.property not in mine), None):
            raise ActionError(f"The function reads {gone!r}, which is not a property of the object")
        if thing := next((p.name for p in d.parameters if p.type == "object" and p.name in {i.parameter for i in each.inputs}), None):
            raise ActionError(f"{thing} is a record. Look up one of its properties first, and hand over that")
        _open(view, d, e)
        kinds = {**LU._kinds(d, _own(each), mine, wanted), **{i.name: CF.P.list_of(theirs[i.linked]) for i in each.inputs if i.linked}}
        if wrong := next((n for n in wanted if kinds[n] != wanted[n]), None):
            raise ActionError(f"{wrong} of {f.name} is a {wanted[wrong]}, and would get a {kinds[wrong]}")


def _open(view: View, d: ActionDefinition, e: LinkedEdit) -> None:
    assert e.each
    read = [(d.object_type_id, i.property) for i in e.each.inputs if i.property]
    read += [(e.object_type_id or "", p) for p in (e.each.sort_by, *(i.linked for i in e.each.inputs)) if p]
    if hidden := next((p for tid, p in read if view.hides(tid, p)), None):
        raise ActionError(f"{hidden} is hidden from some members, so an action cannot work something out with it", 409)


def work_out(conn: Connection, ws: str, d: ActionDefinition, obj: Any, given: dict, linked: list[list]) -> dict[str, dict]:
    """See ``actions._shares``. ``given`` holds the inputs and what the lookups found."""
    ready, view, meter = CF.ready(conn, ws), View.load(conn, ws), CF.P.Meter()
    mine, today = _theirs(conn, ws, d.object_type_id), T.now().date()
    out: dict[str, dict] = {}
    for n, (e, rows) in enumerate(zip((e for e in d.edits if isinstance(e, LinkedEdit)), linked, strict=True)):
        if e.each is None:
            continue
        out[f"{AX.SHARE}{n}"] = found = {}
        if not rows:
            continue
        _open(view, d, e)
        each, theirs, f = e.each, _theirs(conn, ws, e.object_type_id), ready.get(e.each.function)
        if f is None:
            raise ActionError(f"The function {each.function} is gone or no longer works", 409)
        rows = _in_order(rows, each.sort_by, theirs)
        kinds, own = LU._kinds(d, _own(each), mine, {name: kind for name, kind, _ in f.inputs}), LU._given(_own(each), {}, obj, given, view) or {}
        values = {name: F._typed(kinds[name], own.get(name)) for name in kinds}
        for i in each.inputs:
            if i.linked:
                values[i.name] = [F._typed(theirs[i.linked], (r.properties or {}).get(i.linked)) for r in rows]
        try:
            gives = f.call([values[name] for name, _, _ in f.inputs], today, meter, ready)
        except KeyError as exc:
            raise ActionError(f"{f.name} has other inputs than when this action was made. An owner has to save the action again", 409) from exc
        except CF.P.CodeError as exc:
            raise ActionError(f"{f.name} could not work it out: {exc}", 409) from exc
        if gives is None:
            blank = next((n for n, _, able in f.inputs if not able and (values[n] is None or isinstance(values[n], list) and None in values[n] and n not in f.gaps)), None)
            raise ActionError(f"{f.name} needs {blank}, and there is no value for it" + (" on one of the linked records" if isinstance(values.get(blank or ""), list) else "")
                              if blank else f"{f.name} gave nothing for these records", 409)
        if not isinstance(gives, list) or len(gives) != len(rows):
            raise ActionError(f"{f.name} has to give a value for each of the {len(rows)} linked records, and it gave {len(gives) if isinstance(gives, list) else 1}", 409)
        for r, v in zip(rows, CF.plain(gives)):
            if isinstance(v, str) and len(v) > 2_000:
                raise ActionError(f"{f.name} gave a text of more than 2,000 characters", 409)
            if v is not None and jsonable(v) != (r.properties or {}).get(e.property):
                found[r.id] = jsonable(v)
    return out


def _in_order(rows: list, by: str | None, kinds: dict[str, str]) -> list:
    """The records by their value of ``by``. Those that have none, or the same one, follow the order of their ids."""
    if by is None:
        return rows
    keyed = [(F._typed(kinds[by], (r.properties or {}).get(by)), r) for r in rows]
    return [r for _, r in sorted((k for k in keyed if k[0] is not None), key=lambda k: k[0])] + [r for v, r in keyed if v is None]
