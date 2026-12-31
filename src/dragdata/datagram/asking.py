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
from .ask_model import Asker
from .by_function import Hidden, World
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
    if f.model:
        raise ActionError(f"{f.name} asks a model, and a page would do that whenever someone opens it")
    for n, kind, blank in sorted(f.inputs, key=lambda i: i[0] != takes):  # a wrong choice of that input is the better thing to say
        if n == takes:
            if kind.casefold() != P.record_of(type_name or "").casefold():
                raise ActionError(f"{n} of {f.name} is a {kind}, and not a {type_name}")
        elif kind.endswith(P.RECORD):
            if n in given or not blank:
                raise ActionError(f"{n} of {f.name} is a {kind}, so it has to be the chosen record")
        elif CF._value(given.get(n), kind, n) is None and not blank:
            raise ActionError(f"{n} of {f.name} needs a value")


def _work_out(conn: Connection, ws: str, f: P.Function, ready: dict[str, P.Function], given: dict[str, Any], world: World) -> tuple[Any, list[Record] | None]:
    values = [_input(world, n, kind, blank or n in f.gaps, given.get(n)) for n, kind, blank in f.inputs]
    today = T.now().date()
    try:
        out = f.call_on(world, values, today, ready) if f.on_records else f.call(values, today, None, ready)
        return out, _records(world, f, out)
    except CodeError as exc:
        raise ActionError(f"{f.name} could not work it out: {exc}", 409) from exc


def ask(conn: Connection, ws: str, name: str, given: dict[str, Any], view: View, models: list[Asker] | None = None) -> dict:
    """``models`` gets the one that asked a model, for the caller to note what it was told. Without it, no model is asked."""
    ready = CF.ready(conn, ws)
    f = _found(ready, name, given)
    if f.model and models is None:
        raise ActionError(f"{f.name} asks a model, so only a person can ask it, on the Functions page or in an action", 409)
    if f.model:  # what is sent there has to be open to every member, whoever asks
        view = View.load(conn, ws)
    world, today = World(conn, ws, view, "some members" if f.model else "you"), T.now().date()
    if models is not None:
        models.append(world.model)
    out, records = _work_out(conn, ws, f, ready, given, world)

    def shown(r: Any) -> dict:
        return {"id": r.id, "title": r.title, "type": world.types[r.object_type_id]["name"]}
    value = None if records is not None else jsonable(CF.plain(out))
    return {"use": f.use, "about": f.about, "gives": f.gives, "today": today.isoformat() if CF.dated(f, ready) else None,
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


# --------------------------------------------------------------------------- the objects of a metric or a rule
def _lister(ready: dict[str, P.Function], name: str, given: dict[str, Any]) -> P.Function:
    f = ready.get(name)
    if f and f.elsewhere:
        raise ActionError(f"{f.name} asks {f.elsewhere}, and a metric or rule has to give the same for everyone at any time")
    if f and not (f.gives.startswith(P.list_of("")) and f.gives.endswith(P.RECORD)):
        raise ActionError(f"{f.use} gives {'' if f.gives == P.CHANGES else 'a '}{f.gives}. For a condition it has to give a list of records, as in -> list[Invoice]")
    return _found(ready, name, given)


def check_list(conn: Connection, ws: str, name: str, given: dict[str, Any], type_names: Iterable[str]) -> None:
    """Refuse a condition whose function could never list objects of these types."""
    f = _lister(CF.ready(conn, ws), name, given)
    about, may = f.gives.removeprefix(P.list_of("")).removesuffix(P.RECORD), sorted(type_names)
    if about.casefold() not in {t.casefold() for t in may}:  # "not on the list" would then be true for everything
        raise ActionError(f"{f.name} lists {about}, and not {' or '.join(may)}")
    for n, kind, blank in f.inputs:
        if kind.endswith(P.RECORD):
            if n in given or not blank:
                raise ActionError(f"{n} of {f.name} is a {kind}, and a condition has none to give")
        elif CF._value(given.get(n), kind, n) is None and not blank:
            raise ActionError(f"{n} of {f.name} needs a value")


def ids(conn: Connection, ws: str, name: str, given: dict[str, Any]) -> set[str]:
    """The objects that the function lists now."""
    return _run_list(conn, ws, name, given)[0]


def behind(conn: Connection, ws: str, name: str, given: dict[str, Any]) -> set[tuple[str, str]]:
    """Every [type, property] that it reads to list them. The code alone does not tell: ``i[field]`` is known only in a run."""
    return _run_list(conn, ws, name, given)[1]


def _run_list(conn: Connection, ws: str, name: str, given: dict[str, Any]) -> tuple[set[str], set[tuple[str, str]]]:
    """It reads as a viewer who holds no security label, so that a metric or a rule is the same for everyone and tells
    nothing that is hidden from someone."""
    ready = CF.ready(conn, ws)
    f, world = _lister(ready, name, given), World(conn, ws)
    try:
        return {r.id for r in _work_out(conn, ws, f, ready, given, world)[1] or ()}, world.behind
    except ActionError as exc:
        why: BaseException | None = exc
        while why and not isinstance(why, Hidden):
            why = why.__cause__
        if why:  # without its name, as everyone who sees the metric or rule reads this
            raise ActionError(f"The function {f.name} uses something that is hidden from some members", 409) from exc
        raise
