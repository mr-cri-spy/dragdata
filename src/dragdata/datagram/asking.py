"""A question that a function in code answers: a value, or a list of records, for whoever asks and changing nothing.

The function reads records as that person: what is hidden from them stops it, instead of being left out of the answer.
The records it looked at come with the answer, so that a number can be followed to what it was made from.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from pydantic import Field
from sqlalchemy.engine import Connection

from . import actions as AX
from . import code_functions as CF
from . import db as T
from . import small_python as P
from .actions import ActionError, Scalar, _Strict
from .by_function import World
from .pipeline import jsonable
from .small_python import CodeError, Record
from .visibility import View

MAX_SHOWN = 100  # of the records that it looked at


class AskBody(_Strict):
    inputs: dict[str, Scalar | None | list[Scalar | None]] = Field(default_factory=dict, max_length=P.MAX_INPUTS)


def offered(conn: Connection, ws: str) -> list[P.Function]:
    """Those that can be asked. One that says what to change belongs to an action, where a person sees the list first."""
    return [f for f in CF.ready(conn, ws).values() if f.gives != P.CHANGES]


def _found(ready: dict[str, P.Function], name: str, given: Iterable[str]) -> P.Function:
    if (f := ready.get(name)) is None:
        raise ActionError(f"There is no function {name!r} that works", 404)
    if f.gives == P.CHANGES:
        raise ActionError(f"{f.name} says what to change, so only an action can run it")
    if odd := set(given) - {n for n, _, _ in f.inputs}:
        raise ActionError(f"{f.use} has no input {min(odd)}")
    return f


def check(conn: Connection, ws: str, name: str, given: dict[str, Any], takes: str | None, type_name: str | None) -> None:
    """Refuse a question that could never be answered, for a page that asks it again and again. ``takes`` is the input that
    gets the chosen record, which is of ``type_name``. Nobody changes a function until this is saved."""
    CF.hold_all(conn, ws)
    f = _found(CF.ready(conn, ws), name, [*given, *([takes] if takes else [])])
    for n, kind, blank in sorted(f.inputs, key=lambda i: i[0] != takes):  # a wrong choice of that input is the better thing to say
        if n == takes:
            if kind.casefold() != P.record_of(type_name or "").casefold():
                raise ActionError(f"{n} of {f.name} is a {kind}, and not a {type_name}")
        elif kind.endswith(P.RECORD):
            if n in given or not blank:
                raise ActionError(f"{n} of {f.name} is a {kind}, so it has to be the chosen record")
        elif CF._value(given.get(n), kind, n) is None and not blank:
            raise ActionError(f"{n} of {f.name} needs a value")


def ask(conn: Connection, ws: str, name: str, given: dict[str, Any], view: View) -> dict:
    ready = CF.ready(conn, ws)
    f = _found(ready, name, given)
    world = World(conn, ws, view, "you")
    values = [_input(world, n, kind, blank or n in f.gaps, given.get(n)) for n, kind, blank in f.inputs]
    today = T.now().date()
    try:
        out = f.call_on(world, values, today, ready) if f.on_records else f.call(values, today, None, ready)
        records = _records(world, f, out)
    except CodeError as exc:
        raise ActionError(f"{f.name} could not work it out: {exc}", 409) from exc

    def shown(r: Any) -> dict:
        return {"id": r.id, "title": r.title, "type": world.types[r.object_type_id]["name"]}
    value = None if records is not None else jsonable(CF.plain(out))
    return {"use": f.use, "about": f.about, "gives": f.gives, "today": today.isoformat() if CF._dated(f, ready) else None,
            "value": [AX.exact(v) for v in value] if isinstance(value, list) else AX.exact(value),
            "records": None if records is None else [shown(world.rows[r.id]) for r in records],
            "looked_at": {"count": len(world.rows), "records": [shown(r) for r in list(world.rows.values())[:MAX_SHOWN]]}}


def _input(world: World, name: str, kind: str, blank: bool, v: Any) -> Any:
    if not kind.endswith(P.RECORD):
        out = CF._value(v, kind, name)
    elif v in (None, ""):
        out = None
    elif not isinstance(v, str):
        raise ActionError(f"{name} has to be the id of a {kind}")
    else:
        out = world.record(v)
        if P.record_of(world.types.get(out.type_id, {"name": ""})["name"]).casefold() != kind.casefold():
            raise ActionError(f"{name} is a {kind}, and {out.title} is not")
    if not blank and (out is None or isinstance(out, list) and None in out):
        raise ActionError(f"{name} needs a value")
    return out


def _records(world: World, f: P.Function, out: Any) -> list[Record] | None:
    """The records that it gave, or None when it gives values. The type has to be the one that it says."""
    if not f.gives.endswith(P.RECORD):
        return None
    found = [r for r in (out if isinstance(out, list) else [out]) if r is not None]
    want = f.gives.removeprefix(P.list_of("")).casefold()
    if odd := next((r for r in found if P.record_of(world.types[r.type_id]["name"]).casefold() != want), None):
        raise CodeError(f"It gave {odd.title}, which is a {world.types[odd.type_id]['name']}, and not what {f.name} is said to give")
    return found
