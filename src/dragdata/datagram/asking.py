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
from .by_function import Hidden, World, planned, shown
from .pipeline import jsonable
from .small_python import CodeError, Record
from .visibility import View

MAX_SHOWN = 100  # of the records that it looked at
MAX_TURNS, MAX_NAMED, MAX_BRIEF = 5, 5, 200  # what is shown of a line that ran several times, of a list, and of a text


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


def ask(conn: Connection, ws: str, name: str, given: dict[str, Any], view: View, models: bool = False) -> dict:
    """``models``: it may ask a model. The caller sees to it that this is noted, see ``ask_model.noted``."""
    ready = CF.ready(conn, ws)
    f = _found(ready, name, given)
    if f.model and not models:
        raise ActionError(f"{f.name} asks a model, so only a person can ask it, on the Functions page or in an action", 409)
    if f.model:  # what is sent there has to be open to every member, whoever asks
        view = View.load(conn, ws)
    world, today = World(conn, ws, view, "some members" if f.model else "you"), T.now().date()
    world.model.name = f.name
    out, records = _work_out(conn, ws, f, ready, given, world)

    value = None if records is not None else jsonable(CF.plain(out))
    return {"use": f.use, "about": f.about, "gives": f.gives, "today": today.isoformat() if CF.dated(f, ready) else None,
            "value": [AX.exact(v) for v in value] if isinstance(value, list) else AX.exact(value),
            "records": None if records is None else [_named(world, r) for r in records], "model_looked": world.model.trail,
            "looked_at": {"count": len(world.rows), "records": [_named(world, r) for r in list(world.rows.values())[:MAX_SHOWN]]}}


class RunBody(CF.TryBody):
    inputs: dict[str, Scalar | None | list[Scalar | None]] = Field(default_factory=dict, max_length=P.MAX_INPUTS)


def run(conn: Connection, ws: str, body: RunBody, view: View, most: int = MAX_SHOWN) -> dict:
    """What a function does that is not saved yet, for the owner who makes it: what each line works out, what comes out and what it would
    change. Nothing is changed. It reads as the owner, or as a viewer where what comes out is for others to see, as it does once saved.
    ``most`` is how many of the records it tells."""
    ready = CF.ready(conn, ws)
    with CF.by_step(body.steps):
        f = P.read(body.code, ready)
        if problem := CF._strange(conn, ws, f):
            raise ActionError(problem)
    if odd := body.inputs.keys() - {n for n, _, _ in f.inputs}:
        raise ActionError(f"{f.use} has no input {min(odd)}")
    everyone = f.gives == P.CHANGES or f.model
    world = World(conn, ws, View.load(conn, ws) if everyone else view, "some members" if everyone else "you")
    world.model.name = f.name
    values = [_input(world, n, kind, blank or n in f.gaps, body.inputs.get(n)) for n, kind, blank in f.inputs]
    seen: dict[int, dict] = {}

    def note(line: int, v: Any) -> None:
        at = seen.setdefault(line, {"times": 0, "values": []})
        at["times"] += 1
        if at["times"] <= MAX_TURNS:
            at["values"].append(_brief(v))
    today, out, plan, records, problem = T.now().date(), None, None, None, None
    try:
        with CF.by_step(body.steps):
            out = f.call_on(world, values, today, ready, seen=note) if f.on_records else f.call(values, today, None, ready, seen=note)
            if f.gives == P.CHANGES:
                plan = shown(planned(world))
            else:
                records = _records(world, f, out)
    except ActionError as exc:
        problem = str(exc)
    lines = body.code.splitlines()
    given = plan is None and records is None and problem is None
    value = jsonable(CF.plain(out)) if given else None
    return {"use": f.use, "gives": f.gives, "problem": problem, "today": today.isoformat() if CF.dated(f, ready) else None,
            "value": [AX.exact(v) for v in value] if isinstance(value, list) else AX.exact(value),
            "records": None if records is None else [_named(world, r) for r in records[:most]], "of": len(records or ()), "changes": plan, "model_looked": world.model.trail,
            "seen": [{"line": n, "step": body.steps.step_at(n) if body.steps else None, "name": lines[n - 1].split("=")[0].strip(" +-*/"), **at}
                     for n, at in sorted(seen.items())],
            "looked_at": {"count": len(world.rows), "records": [_named(world, r) for r in list(world.rows.values())[:MAX_SHOWN]]}}


def _named(world: World, r: Any) -> dict:
    row = world.rows[r.id]
    return {"id": row.id, "title": row.title, "type": world.types[row.object_type_id]["name"]}


def _brief(v: Any) -> str:
    """A value in a few words, for the list of what each line worked out."""
    if isinstance(v, list | tuple):
        return f"{len(v)}: {', '.join(_brief(x) for x in v[:MAX_NAMED])}{', …' if len(v) > MAX_NAMED else ''}" if v else "an empty list"
    if isinstance(v, dict):
        return ", ".join(f"{_brief(k)}: {_brief(x)}" for k, x in list(v.items())[:P.MAX_INPUTS])
    text = "blank" if v in (None, "") else P._say(v)
    return text if len(text) <= MAX_BRIEF else text[:MAX_BRIEF] + "…"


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
