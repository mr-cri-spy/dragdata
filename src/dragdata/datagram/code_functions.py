"""Functions that an owner writes in code, for what a formula cannot say: steps, loops and tables of rates.

A formula calls one by its name, ``late_fee(amount, days_late)``, so it works wherever a formula does: on an object
type, in metrics and rules, and inside an action. The code is a small part of Python that ``small_python`` runs itself.

A function is saved with examples of what it must give, and is not saved while one of them comes out different. Every
version is kept. While something uses a function, what goes in and what comes out stay of the same kind.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from decimal import Decimal, localcontext
from typing import Any

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.engine import Connection

from . import db as T
from . import linked as L
from . import small_python as P
from .actions import ActionError, Scalar, _Strict

C = T.code_functions
MAX_FUNCTIONS, MAX_EXAMPLES, KEPT = 50, 20, 20
MAX_GIVEN = 100  # values in one list of an example


_ANSWER: ContextVar[P.Meter | None] = ContextVar("steps_of_one_answer", default=None)


@contextmanager
def one_answer() -> Iterator[None]:
    """All that is worked out inside shares one limit of steps, such as the parts of a metric and the days of its chart."""
    if _ANSWER.get():
        yield
        return
    before = _ANSWER.set(P.Meter())
    try:
        yield
    finally:
        _ANSWER.reset(before)


class Example(_Strict):
    given: list[Scalar | None | list[Scalar | None]] = Field(max_length=P.MAX_INPUTS)
    gives: Scalar | None | list[Scalar | None] = None
    today: date | None = None  # for a function that uses today(): the day on which this holds


class CodeBody(_Strict):
    code: str = Field(min_length=1, max_length=P.MAX_CODE)
    examples: list[Example] = Field(default_factory=list, max_length=MAX_EXAMPLES)
    replaces: int = Field(default=0, ge=0)  # the version that was open, or 0 for a new one


class TryBody(_Strict):
    code: str = Field(min_length=1, max_length=P.MAX_CODE)
    examples: list[Example] = Field(default_factory=list, max_length=MAX_EXAMPLES)


# --------------------------------------------------------------------------- the list
def _current(conn: Connection, ws: str) -> list[Any]:
    last = sa.select(C.c.name, sa.func.max(C.c.version).label("version")).where(C.c.workspace_id == ws).group_by(C.c.name).subquery()
    return list(conn.execute(sa.select(C).join(last, sa.and_(C.c.name == last.c.name, C.c.version == last.c.version)).where(
        C.c.workspace_id == ws, C.c.deleted.is_(False)).order_by(C.c.name)))


def own(conn: Connection, ws: str) -> dict[str, tuple[Callable, str, str]]:
    """The functions of a workspace as ``formulas.FUNCTIONS`` lists its own. All that is worked out with one such list
    shares one limit of steps, and so does all that ``one_answer`` holds."""
    meter, all_of_them = _ANSWER.get() or P.Meter(), _ready(_current(conn, ws))
    return {f.name: (_called(f, meter, all_of_them), f.use, f.about or "Written in code by an owner") for f in all_of_them.values()}


def ready(conn: Connection, ws: str) -> dict[str, P.Function]:
    """The functions by name, for something other than a formula to call."""
    return _ready(_current(conn, ws))


def _ready(rows: Iterable[Any]) -> dict[str, P.Function]:
    """The functions that can be called. One written for a later version of this program cannot, nor can one that calls it:
    the formulas that use it say that it is not there."""
    out: dict[str, P.Function] = {}
    left = list(rows)
    while left:
        waits = []
        for r in left:  # those that others call have to be there first
            try:
                out[r.name] = P.read(r.code, out)
            except P.CodeError:
                waits.append(r)
        if len(waits) == len(left):
            break
        left = waits
    return dict(sorted(out.items()))


def _called(f: P.Function, meter: P.Meter, others: dict[str, P.Function]) -> Callable[[list[Any]], Any]:
    from .formulas import EMPTY, Expr, FormulaError  # it builds on this module

    def make(args: list[Any]) -> Any:
        if len(args) != len(f.inputs):
            raise FormulaError(f"{f.use} takes {len(f.inputs)} value{'' if len(f.inputs) == 1 else 's'}, not {len(args)}")
        for a, (name, kind, _) in zip(args, f.inputs):
            if a.kind not in (kind, EMPTY):
                raise FormulaError(f"{name} of {f.name} is a {kind}, and got a {a.kind}")

        def run(env: tuple[Callable[[str], Any], date]) -> Any:
            try:
                out = f.call([a.run(env) for a in args], env[1], meter, others)
            except P.CodeError:  # as with a division by zero in a formula, it is not known
                return None
            return None if out == "" else out
        return Expr(f.gives, run)
    return make


def listed(conn: Connection, ws: str) -> list[dict]:
    out = []
    kept: dict[str, list[dict]] = {}
    for r in conn.execute(sa.select(C.c.name, C.c.version, C.c.code, C.c.created_by, C.c.created_at, C.c.deleted).where(
            C.c.workspace_id == ws).order_by(C.c.version.desc())):
        kept.setdefault(r.name, []).append({"version": r.version, "code": r.code, "by": r.created_by, "at": r.created_at, "deleted": r.deleted})
    rows = _current(conn, ws)
    others = _ready(rows)
    for r in rows:
        item = {"name": r.name, "version": r.version, "code": r.code, "examples": r.examples, "by": r.created_by, "at": r.created_at,
                "used_by": users(conn, ws, r.name), "earlier": [v for v in kept[r.name][1:] if not v["deleted"]][:KEPT], "problem": None}
        try:
            out.append({**item, **_described(P.read(r.code, others))})
        except P.CodeError as exc:
            out.append({**item, "use": r.name, "about": "", "inputs": [], "gives": None, "problem": str(exc)})
    return out


def _described(f: P.Function) -> dict:
    return {"use": f.use, "about": f.about, "gives": f.gives, "inputs": [
        {"name": n, "kind": k, "blank": b or n in f.gaps} for n, k, b in f.inputs]}


# --------------------------------------------------------------------------- trying it
def _value(v: Any, kind: str, what: str) -> Any:
    """What a person filled in, as the code gets it."""
    from .formulas import _typed
    if one := next((k for k in P.KINDS.values() if kind == P.list_of(k)), None):
        if not isinstance(v, list) or len(v) > MAX_GIVEN:
            raise ActionError(f"{what} has to be a list of up to {MAX_GIVEN} values")
        return [_value(x, one, f"Each value of {what}") for x in v]
    if v in (None, ""):
        return None
    if isinstance(v, list):
        raise ActionError(f"{what} has to be one {kind}")
    out = _typed(kind, v)
    if out is None or (kind == P.TEXT and not isinstance(v, str)):
        raise ActionError(f"{what} has to be a {kind}")
    return out


def plain(v: Any) -> Any:
    """What the code gave, as it is shown and written. An empty text is a blank."""
    from .formulas import _shown
    return [plain(x) for x in v] if isinstance(v, list) else None if v == "" else _shown(v)


def _same(a: Any, b: Any) -> bool:
    # Ten decimals are what is shown and written, so an example does not have to spell out a third.
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(None if x == "" else x, y) for x, y in zip(a, b))
    with localcontext(prec=60):  # the usual 28 digits are too few for a long number with ten decimals
        return round(a, 10) == round(b, 10) if isinstance(a, Decimal) and isinstance(b, Decimal) else a == b


def attempt(conn: Connection, ws: str, body: TryBody | CodeBody) -> dict:
    """What the function gives for each example, and whether that is what was said. No object is read, and nothing is saved."""
    return _attempt(body.code, body.examples, _ready(_current(conn, ws)))


def _attempt(code: str, examples: list[Example], others: dict[str, P.Function]) -> dict:
    f = P.read(code, others)
    out = []
    for n, e in enumerate(examples, 1):
        if len(e.given) != len(f.inputs):
            raise ActionError(f"Example {n} has {len(e.given)} values, and {f.use} takes {len(f.inputs)}")
        given = [_value(v, kind, f"{name} in example {n}") for v, (name, kind, _) in zip(e.given, f.inputs)]
        said = _value(e.gives, f.gives, f"What example {n} gives")
        try:
            got, problem = f.call(given, e.today or T.now().date(), None, others), None
            got = None if got == "" else got
        except P.CodeError as exc:
            got, problem = None, str(exc)
        out.append({"gives": plain(got), "problem": problem, "right": problem is None and _same(got, said)})
    return {**_described(f), "examples": out}


# --------------------------------------------------------------------------- who uses it
def calls(text: str) -> set[str]:
    """The names that a formula follows with a bracket."""
    from .formulas import FormulaError, tokens
    try:
        found = list(tokens(text))
    except FormulaError:
        return set()
    return {word.lower() for (kind, word), (_, then) in zip(found, found[1:]) if kind == "name" and then == "("}


def users(conn: Connection, ws: str, name: str) -> list[str]:
    c, a, t = T.calculated_properties.c, T.action_types.c, T.object_types.c
    out = [f"{r.type}.{r.name}" for r in conn.execute(sa.select(t.name.label("type"), c.name, c.formula).join(
        T.object_types, t.id == c.object_type_id).where(c.workspace_id == ws).order_by(t.name, c.name)) if name in calls(r.formula)]
    out += [r.title for r in conn.execute(sa.select(a.title, a.definition).where(a.workspace_id == ws, a.status == "active").order_by(a.title))
            if any(name in calls(k.get("formula") or "") for k in r.definition.get("lookups", ()))
            or any((e.get("each") or {}).get("function") == name for e in r.definition["edits"])]
    for r in _current(conn, ws):
        try:
            if any(name == called for called, _, _ in P.parsed(r.code).calls):
                out.append(f"{r.name} (function)")
        except P.CodeError:
            continue
    return out


# --------------------------------------------------------------------------- saving
def hold(conn: Connection, ws: str, texts: Iterable[str]) -> None:
    """Before a formula that calls a function is saved: until that is done, nobody changes or deletes a function."""
    from .formulas import FUNCTIONS
    if any(calls(t) - FUNCTIONS.keys() - L.FUNCTIONS.keys() for t in texts):
        _lock(conn, ws, "_shared")


def hold_all(conn: Connection, ws: str) -> None:
    """The same for what names a function outside a formula."""
    _lock(conn, ws, "_shared")


def _lock(conn: Connection, ws: str, how: str = "") -> None:
    if conn.dialect.name == "postgresql":
        conn.execute(sa.text(f"SELECT pg_advisory_xact_lock{how}(7265202, hashtext(:ws))"), {"ws": ws})
    else:  # SQLite has one writer at a time: a change of nothing makes this one it before it looks who uses what
        conn.execute(C.update().where(sa.false()).values(version=C.c.version))


def save(conn: Connection, ws: str, body: CodeBody, user: dict) -> dict:
    from .formulas import FUNCTIONS, RESERVED
    _lock(conn, ws)
    rows = _current(conn, ws)
    others, have = _ready(rows), {r.name: r for r in rows}
    f = P.read(body.code, others)
    if f.name in FUNCTIONS or f.name in L.FUNCTIONS or f.name in RESERVED:
        raise ActionError(f"Formulas already have a function {f.name}. Give yours another name", 409)
    if not body.examples:
        raise ActionError("Give at least one example of what it must give. It is tried again each time someone changes the function")
    if wrong := _wrong(body.code, body.examples, others):
        raise ActionError(wrong)
    old = have.get(f.name)
    if (old.version if old else 0) != body.replaces:
        raise ActionError(f"There is already a function {f.name}" if old and not body.replaces else
                          f"Someone changed or deleted {f.name} since you opened it, or you gave it another name. Open it again first", 409)
    if old is None and len(have) >= MAX_FUNCTIONS:
        raise ActionError(f"A workspace can have {MAX_FUNCTIONS} functions. Delete one first", 409)
    if old and _shape(old.code) not in (None, _shape(body.code)) and (used := users(conn, ws, f.name)):
        raise ActionError(f"{used[0]} uses {f.name}, so its inputs and what it gives have to stay of the same kind. "
                          "Make another function for a different one", 409)
    others[f.name] = f
    for name, other in others.items():
        if name != f.name and f.name in P.behind(other, others) and (
                wrong := _wrong(have[name].code, [Example(**e) for e in have[name].examples], others)):
            raise ActionError(f"{name} calls {f.name}, and would no longer give what its examples say. {wrong}", 409)
    version = _add(conn, ws, f.name, body.code, [e.model_dump(mode="json") for e in body.examples], user)
    return {"name": f.name, "version": version}


def _wrong(code: str, examples: list[Example], others: dict[str, P.Function]) -> str | None:
    """The first example that does not come out as it says."""
    for n, e in enumerate(_attempt(code, examples, others)["examples"], 1):
        if not e["right"]:
            return f"Example {n}: " + (e["problem"] or f"it gives {'nothing' if e['gives'] is None else e['gives']}, and not what the example says")
    return None


def _shape(code: str) -> tuple | None:
    try:
        f = P.parsed(code)
    except P.CodeError:
        return None
    return tuple(kind for _, kind, _ in f.inputs), f.gives


def _add(conn: Connection, ws: str, name: str, code: str, examples: list, user: dict, deleted: bool = False) -> int:
    last = conn.execute(sa.select(sa.func.max(C.c.version)).where(C.c.workspace_id == ws, C.c.name == name)).scalar() or 0
    conn.execute(C.insert().values(id=T.new_id("fn"), workspace_id=ws, name=name, version=last + 1, code=code, examples=examples,
                                   deleted=deleted, created_by=user["email"], created_at=T.now()))
    return last + 1


def delete(conn: Connection, ws: str, name: str, version: int, user: dict) -> None:
    """It stays in the history, as a version that says it was deleted."""
    _lock(conn, ws)
    old = next((r for r in _current(conn, ws) if r.name == name), None)
    if old is None:
        raise ActionError("Function not found", 404)
    if old.version != version:
        raise ActionError(f"Someone changed {name} since you opened this page. Look at it again first", 409)
    if used := users(conn, ws, name):
        raise ActionError(f"{used[0]} uses {name}. Change or delete that one first", 409)
    _add(conn, ws, name, old.code, old.examples, user, deleted=True)
