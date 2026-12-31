"""Functions that an owner writes in code, for what a formula cannot say: steps, loops and tables of rates.

A formula calls one by its name, ``late_fee(amount, days_late)``, so it works wherever a formula does: on an object
type, in metrics and rules, inside an action, and in the steps and checks of a table. The code is a small part of Python that ``small_python`` runs itself.

A function is saved with examples of what it must give, and is not saved while one of them comes out different. Every
version is kept. An owner can also put one together from steps, which ``by_steps`` turns into this code. While something uses a function, what goes in and what comes out stay of the same kind.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from decimal import Decimal, localcontext
from typing import Any

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import linked as L
from . import small_python as P
from .actions import ActionError, Scalar, _Strict
from .by_steps import Steps

C, S = T.code_functions, T.function_steps
MAX_FUNCTIONS, MAX_EXAMPLES, KEPT = 50, 20, 20
MAX_GIVEN = 100  # values in one list of an example
LINE = re.compile(r"Line (\d+): ")
_BY_AN_OWNER = "Written in code by an owner"
_DATED = "uses today(), which would make old rows out of date. Use it in a formula of the object type instead"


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


class _Written(_Strict):
    """As code, or as the steps that it is made from."""
    code: str = Field(default="", max_length=P.MAX_CODE)
    steps: Steps | None = None

    @model_validator(mode="after")
    def _one(self) -> _Written:
        if self.steps:
            self.code = self.steps.code()  # whatever was sent with them, so the two never differ
        if not self.code:
            raise ValueError("Write the function, or give its steps")
        return self


class CodeBody(_Written):
    examples: list[Example] = Field(default_factory=list, max_length=MAX_EXAMPLES)
    replaces: int = Field(default=0, ge=0)  # the version that was open, or 0 for a new one

    @property
    def name(self) -> str:
        return P.parsed(self.code).name


class TryBody(_Written):
    examples: list[Example] = Field(default_factory=list, max_length=MAX_EXAMPLES)


# --------------------------------------------------------------------------- the list
def _current(conn: Connection, ws: str) -> list[Any]:
    last = sa.select(C.c.name, sa.func.max(C.c.version).label("version")).where(C.c.workspace_id == ws).group_by(C.c.name).subquery()
    return list(conn.execute(sa.select(C).join(last, sa.and_(C.c.name == last.c.name, C.c.version == last.c.version)).where(
        C.c.workspace_id == ws, C.c.deleted.is_(False)).order_by(C.c.name)))


def own(conn: Connection, ws: str) -> dict[str, tuple[Callable, str, str]]:
    """The functions of a workspace as ``formulas.FUNCTIONS`` lists its own. All that is worked out with one such list
    shares one limit of steps, and so does all that ``one_answer`` holds."""
    return for_types(conn, ws)[0]


def for_types(conn: Connection, ws: str) -> tuple[dict[str, tuple[Callable, str, str]], dict[str, P.Function], P.Meter]:
    """``own``, with every function by name and the steps that are left, for the formulas of a type: they can also hand
    their record to a function that reads records."""
    meter, all_of_them = _ANSWER.get() or P.Meter(), _ready(_current(conn, ws))
    return ({f.name: (_called(f, meter, all_of_them), f.use, f.about or _BY_AN_OWNER) for f in all_of_them.values() if not f.on_records},
            all_of_them, meter)


def for_a_record(conn: Connection, ws: str) -> list[dict]:
    """The functions on records that a formula can call, as it writes them, with the type whose formulas can. None is any type."""
    out = []
    for f in ready(conn, ws).values():
        kinds = {k for _, k, _ in f.inputs if k.endswith(P.RECORD)}
        if f.on_records and not f.elsewhere and f.gives in P.KINDS.values() and len(kinds) < 2:
            use = f"{f.name}({', '.join('this' if k.endswith(P.RECORD) else n for n, k, _ in f.inputs)})"
            out.append({"use": use, "what": f.about or _BY_AN_OWNER, "type": min(kinds).removesuffix(P.RECORD) if kinds else None})
    return out


def own_for_rows(conn: Connection, ws: str) -> dict[str, tuple[Callable, str, str]]:
    """The same for the steps and checks of a table, where the same row has to give the same on every day."""
    found, all_of_them = own(conn, ws), ready(conn, ws)

    def never(name: str) -> Callable[[list[Any]], Any]:
        def make(args: list[Any]) -> Any:
            from .formulas import FormulaError
            raise FormulaError(f"{name} {_DATED}")
        return make
    return {n: (never(n), *f[1:]) if dated(all_of_them[n], all_of_them) else f for n, f in found.items()}


def offered_for_rows(conn: Connection, ws: str) -> list[dict]:
    """Those that a step or check of a table can call. It has no linked records, so there is nothing to make a list from."""
    lists = {P.list_of(k) for k in P.KINDS.values()}
    fs = ready(conn, ws)
    return [{"use": f.use, "what": f.about or _BY_AN_OWNER} for f in fs.values()
            if not f.on_records and not dated(f, fs) and not lists & {f.gives, *(k for _, k, _ in f.inputs)}]


def dated(f: P.Function, others: dict[str, P.Function]) -> bool:
    """Whether it asks for today, also through another."""
    return f.dated or any(others[n].dated for n in P.behind(f, others))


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


def fits(f: P.Function, args: list[Any]) -> None:
    """Refuse values of another number or kind than the function takes."""
    from .formulas import EMPTY, FormulaError  # it builds on this module
    if len(args) != len(f.inputs):
        raise FormulaError(f"{f.use} takes {len(f.inputs)} value{'' if len(f.inputs) == 1 else 's'}, not {len(args)}")
    for a, (name, kind, _) in zip(args, f.inputs):
        if a.kind.casefold() != kind.casefold() and a.kind != EMPTY:
            raise FormulaError(f"{name} of {f.name} is a {kind}, and got a {a.kind}" + (
                ". Write this for the record itself" if kind.endswith(P.RECORD) and not a.kind.endswith(P.RECORD) else ""))


def _called(f: P.Function, meter: P.Meter, others: dict[str, P.Function]) -> Callable[[list[Any]], Any]:
    from .formulas import Expr  # it builds on this module

    def make(args: list[Any]) -> Any:
        fits(f, args)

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
    for r in conn.execute(sa.select(C.c.name, C.c.version, C.c.code, C.c.created_by, C.c.created_at, C.c.deleted, S.c.definition).select_from(
            C.outerjoin(S)).where(C.c.workspace_id == ws).order_by(C.c.version.desc())):
        kept.setdefault(r.name, []).append({"version": r.version, "code": r.code, "steps": r.definition, "by": r.created_by, "at": r.created_at, "deleted": r.deleted})
    rows = _current(conn, ws)
    others, uses = _ready(rows), _uses(conn, ws)
    t = T.object_types.c
    types = {r.name.casefold(): r.id for r in conn.execute(sa.select(t.id, t.name).where(t.workspace_id == ws, t.status != "rejected"))}
    for r in rows:
        item = {"name": r.name, "version": r.version, "code": r.code, "steps": kept[r.name][0]["steps"], "examples": r.examples, "by": r.created_by, "at": r.created_at,
                "used_by": _of(uses, r.name), "earlier": [v for v in kept[r.name][1:] if not v["deleted"]][:KEPT], "problem": None}
        try:
            f = P.read(r.code, others)
            shape = _described(f)
            for i in shape["inputs"]:  # so that a page can offer the records to choose from
                if i["kind"].endswith(P.RECORD):
                    i["object_type_id"] = types.get(i["kind"].removesuffix(P.RECORD).casefold())
            out.append({**item, **shape, "problem": _strange(conn, ws, f)})
        except P.CodeError as exc:
            out.append({**item, "use": r.name, "about": "", "inputs": [], "gives": None, "problem": str(exc)})
    return out


def _described(f: P.Function) -> dict:
    return {"use": f.use, "about": f.about, "gives": f.gives, "on_records": f.on_records, "asks": sorted({n for n, _, _ in f.asks}), "asks_model": f.model, "inputs": [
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


def now(conn: Connection, ws: str, name: str) -> dict | None:
    """How a function is at the moment, for a draft to compare with."""
    return next(({"name": r.name, "version": r.version, "code": r.code, "examples": r.examples} for r in _current(conn, ws) if r.name == name), None)


def attempt(conn: Connection, ws: str, body: TryBody | CodeBody) -> dict:
    """What the function gives for each example, and whether that is what was said. No object is read, and nothing is saved."""
    others = _ready(_current(conn, ws))
    with by_step(body.steps):
        if problem := _strange(conn, ws, P.read(body.code, others)):
            raise ActionError(problem)
        return {**_attempt(body.code, body.examples, others), "code": body.code}


@contextmanager
def by_step(steps: Steps | None) -> Iterator[None]:
    """What went wrong on a line of the code is said of the step that the line comes from, as nobody wrote that line."""
    try:
        yield
    except ActionError as exc:
        found = LINE.match(str(exc))
        if steps is None or not found:
            raise
        at = steps.step_at(int(found[1]))
        raise ActionError((f"Step {at}: " if at and at[0].isdigit() else f"{at.capitalize()}: " if at else "") + str(exc)[found.end():], exc.status) from exc


def _strange(conn: Connection, ws: str, f: P.Function) -> str | None:
    """A type or property that a function on records names and that is not there."""
    if f.on_tables:
        return f"{f.name} works on whole tables. Write it as a step of a combined table"
    from .by_function import names_problem  # it builds on this module
    return names_problem(conn, ws, f)


def _attempt(code: str, examples: list[Example], others: dict[str, P.Function]) -> dict:
    f = P.read(code, others)
    if f.on_records and examples:
        raise ActionError(f"{f.name} {f'asks {f.elsewhere}, so what it gives is not always the same' if f.elsewhere else 'works on records, and an example holds none'}. {'The form of its action shows what it would change' if f.gives == P.CHANGES else 'Ask it instead' if f.elsewhere else 'Ask it about a record instead'}")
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
    return _of(_uses(conn, ws), name)


def _of(uses: list[tuple[str, set[str]]], name: str) -> list[str]:
    return [who for who, names in uses if name in names]


def _uses(conn: Connection, ws: str) -> list[tuple[str, set[str]]]:
    """All that can call a function, with the names it calls."""
    c, a, t = T.calculated_properties.c, T.action_types.c, T.object_types.c
    out = [(f"{r.type}.{r.name}", calls(r.formula)) for r in conn.execute(sa.select(t.name.label("type"), c.name, c.formula).join(
        T.object_types, t.id == c.object_type_id).where(c.workspace_id == ws).order_by(t.name, c.name))]
    for r in conn.execute(sa.select(a.title, a.definition).where(a.workspace_id == ws, a.status == "active").order_by(a.title)):
        out.append((r.title, _called_in(r.definition.get("lookups", ())) | {(e.get("each") or e).get("function") for e in r.definition["edits"]}
                 | {k.get("function") for k in r.definition.get("lookups", ())}))
    out += [(who, names) for who, names, _ in _tables(conn, ws)]
    d = T.dashboards.c
    out += [(f"{r.name} (dashboard)", {t.get("function") for t in r.definition["tiles"]}) for r in conn.execute(
        sa.select(d.name, d.definition).where(d.workspace_id == ws).order_by(d.name))]
    m = T.measures.c
    out += [(r.title, {k.get("function") for k in r.definition.get("conditions", ())}) for r in conn.execute(
        sa.select(m.title, m.definition).where(m.workspace_id == ws).order_by(m.title))]
    out += [(f"{who} (finding duplicates)", {d["judge"]["function"]}) for who, _, d in _judges(conn, ws)]
    for r in _current(conn, ws):
        try:
            out.append((f"{r.name} (function)", {called for called, _, _ in P.parsed(r.code).calls}))
        except P.CodeError:
            continue
    return out


def _lists_for(conn: Connection, ws: str, name: str) -> list[str]:
    """The metrics and rules that are about the records that a function lists."""
    m = T.measures.c
    return [r.title for r in conn.execute(sa.select(m.title, m.definition).where(m.workspace_id == ws).order_by(m.title))
            if any(k.get("function") == name for k in r.definition.get("conditions", ()))]


def _judges(conn: Connection, ws: str) -> list[tuple[str, str, dict]]:
    """The types whose duplicates a function judges, see ``matching``: the name of each, its row there and what the owners said."""
    s, t = T.matching.c, T.object_types.c
    return [(r.name, r.id, r.definition) for r in conn.execute(sa.select(t.name, s.id, s.definition).join(
        T.object_types, t.id == s.object_type_id).where(s.workspace_id == ws).order_by(t.name)) if r.definition.get("judge")]


def _filled(conn: Connection, ws: str, name: str) -> list[tuple[str, set[str]]]:
    """What asks the function by the names of its inputs, and not by their order as a formula does, with those it fills in."""
    a, d, m = T.action_types.c, T.dashboards.c, T.measures.c
    out: list[tuple[str, set[str]]] = []
    for r in conn.execute(sa.select(a.title, a.definition).where(a.workspace_id == ws, a.status == "active").order_by(a.title)):
        asks = [*r.definition.get("lookups", ()), *(e.get("each") or e for e in r.definition["edits"])]
        out += [(r.title, {i["name"] for i in x.get("inputs", ())}) for x in asks if x.get("function") == name]
    for r in conn.execute(sa.select(d.name, d.definition).where(d.workspace_id == ws).order_by(d.name)):
        out += [(f"{r.name} (dashboard)", {*t.get("inputs", ()), *([t["takes"]] if t.get("takes") else [])})
                for t in r.definition["tiles"] if t.get("function") == name]
    for r in conn.execute(sa.select(m.title, m.definition).where(m.workspace_id == ws).order_by(m.title)):
        out += [(r.title, {*c.get("inputs", ())}) for c in r.definition.get("conditions", ()) if c.get("function") == name]
    out += [(f"{who} (finding duplicates)", {*j["first"], *j["second"]}) for who, _, d in _judges(conn, ws) if (j := d["judge"])["function"] == name]
    return out


def _unfilled(conn: Connection, ws: str, before: str, f: P.Function) -> tuple[str, str] | None:
    """Who could no longer ask the function after this change, and why. ``users`` looks after the kinds in their order."""
    try:
        was = {n: (kind, blank) for n, kind, blank in P.parsed(before).inputs}
    except P.CodeError:
        return None
    now = {n: (kind, blank) for n, kind, blank in f.inputs}
    for who, names in _filled(conn, ws, f.name):
        for n in sorted(names & was.keys()):
            if n not in now:
                return who, f"{n} would be gone"
            if now[n][0] != was[n][0]:
                return who, f"{n} would be a {now[n][0]}"
        for n, (_, blank) in now.items():
            if n not in names and not blank and was.get(n, ("", True))[1]:
                return who, f"{n} is left out there and would need a value"
    return None


def _called_in(items: Iterable[dict]) -> set[str]:
    return set().union(*(_calls_of_code(x["code"]) if x.get("op") == "code" else calls(x.get("formula") or "") for x in items))


def _calls_of_code(code: str) -> set[str]:
    try:
        return {name for name, _, _ in P.parsed(code).calls}
    except P.CodeError:  # written for a later version of this program
        return set()


def _tables(conn: Connection, ws: str) -> list[tuple[str, set[str], str | None]]:
    """The steps and checks of tables, with the names they call, and the source whose rows the steps make."""
    s, r, k, f = T.data_sources.c, T.source_readings.c, T.source_checks.c, T.file_checks.c
    out: list[tuple[str, set[str], str | None]] = []
    for x in conn.execute(sa.select(s.id, s.name, s.config, r.reading, k.checks).select_from(
            T.data_sources.outerjoin(T.source_readings, r.source_id == s.id).outerjoin(T.source_checks, k.source_id == s.id)).where(
            s.workspace_id == ws).order_by(s.name)):
        steps = x.config["steps"] if x.config["kind"] == "tables" else (x.reading or {}).get("steps", ())
        out += [(f"{x.name} (steps)", _called_in(steps), x.id), (f"{x.name} (checks)", _called_in(x.checks or ()), None)]
    out += [(f"{x.files} (checks)", _called_in(x.checks), None) for x in conn.execute(
        sa.select(f.files, f.checks).where(f.workspace_id == ws).order_by(f.files))]
    return out


def _make_again(conn: Connection, ws: str, names: set[str]) -> None:
    """The rows of a table that these functions worked out are of the code as it was. A combined table that follows its
    tables is made again now, and a source reads everything at its next pull, not only what changed."""
    from .source_reading import read_whole
    s = T.data_sources
    for sid in [x for _, called, x in _tables(conn, ws) if x and called & names]:
        conn.execute(s.update().where(s.c.id == sid, s.c.every == "change").values(next_run_at=T.now()))
        read_whole(conn, sid)
    for _, row_id, d in _judges(conn, ws):  # and pairs that it judged are judged again
        if d["judge"]["function"] in names:
            conn.execute(T.matching.update().where(T.matching.c.id == row_id).values(look_at=T.now(), updated_at=T.now()))


# --------------------------------------------------------------------------- saving
def hold(conn: Connection, ws: str, texts: Iterable[str]) -> None:
    """Before a formula that calls a function is saved: until that is done, nobody changes or deletes a function."""
    from .formulas import FUNCTIONS
    if any(calls(t) - FUNCTIONS.keys() - L.FUNCTIONS.keys() for t in texts):
        _lock(conn, ws, "_shared")


def hold_for_rows(conn: Connection, ws: str, items: Iterable[Any]) -> None:
    """``hold`` for the steps or checks of a table, which may name a function that is gone since they were tried."""
    from .formulas import FUNCTIONS, RESERVED
    names = _called_in(x.model_dump() for x in items) - FUNCTIONS.keys() - set(RESERVED)
    if not names:
        return
    hold_all(conn, ws)
    fs = ready(conn, ws)
    for name in sorted(names):
        if name not in fs:
            raise ActionError(f"There is no function {name} here")
        if dated(fs[name], fs):
            raise ActionError(f"{name} {_DATED}")


def hold_all(conn: Connection, ws: str) -> None:
    """The same for what names a function outside a formula."""
    _lock(conn, ws, "_shared")


def _lock(conn: Connection, ws: str, how: str = "") -> None:
    if conn.dialect.name == "postgresql":
        conn.execute(sa.text(f"SELECT pg_advisory_xact_lock{how}(7265202, hashtext(:ws))"), {"ws": ws})
    else:  # SQLite has one writer at a time: a change of nothing makes this one it before it looks who uses what
        conn.execute(C.update().where(sa.false()).values(version=C.c.version))


def save(conn: Connection, ws: str, body: CodeBody, user: dict) -> dict:
    with by_step(body.steps):
        return _save(conn, ws, body, user)


def _save(conn: Connection, ws: str, body: CodeBody, user: dict) -> dict:
    from .formulas import FUNCTIONS, RESERVED
    _lock(conn, ws)
    rows = _current(conn, ws)
    others, have = _ready(rows), {r.name: r for r in rows}
    f = P.read(body.code, others)
    if f.name in FUNCTIONS or f.name in L.FUNCTIONS or f.name in RESERVED:
        raise ActionError(f"Formulas already have a function {f.name}. Give yours another name", 409)
    if f.name in P.ON_RECORDS and f.name not in have:  # one from before these words meant something goes on
        raise ActionError(f"{f.name} already means something in a function that works on records. Give yours another name", 409)
    if problem := _strange(conn, ws, f):
        raise ActionError(problem)
    if not body.examples and not f.on_records:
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
    if old and (lost := _unfilled(conn, ws, old.code, f)):
        raise ActionError(f"{lost[0]} fills in the inputs of {f.name} by their names, and {lost[1]}. Keep that input as it is, or change {lost[0]} first", 409)
    if old and f.on_records and f.name in others and not others[f.name].on_records and (used := users(conn, ws, f.name)):
        raise ActionError(f"{used[0]} uses {f.name}, so it cannot begin to read or change records. Make another function for that", 409)
    if f.elsewhere and (used := _lists_for(conn, ws, f.name)):
        raise ActionError(f"{used[0]} is about what {f.name} lists, so it cannot begin to ask {f.elsewhere}. Make another function for that", 409)
    others[f.name] = f
    follow = {name for name, other in others.items() if name != f.name and f.name in P.behind(other, others)}
    if old and dated(f, others) and (rows_of := next((who for who, called in (
            *((who, called) for who, called, _ in _tables(conn, ws)), *((f"{who} (finding duplicates)", {d["judge"]["function"]}) for who, _, d in _judges(conn, ws)))
            if called & {f.name, *follow}), None)):
        raise ActionError(f"{rows_of} uses {f.name}, where the same values have to give the same on every day. So it cannot use today()", 409)
    for name in sorted(follow):
        if wrong := _wrong(have[name].code, [Example(**e) for e in have[name].examples], others):
            raise ActionError(f"{name} calls {f.name}, and would no longer give what its examples say. {wrong}", 409)
    from .formulas import troubles
    before = troubles(conn, ws) if old and f.on_records else {}
    version = _add(conn, ws, f.name, body.code, [e.model_dump(mode="json") for e in body.examples], user, steps=body.steps)
    if old and f.on_records and (new := {k: why for k, why in troubles(conn, ws).items() if k not in before}):
        raise ActionError("{} uses it and would stop working: {}".format(*min(new.items())), 409)
    if old and old.code != body.code:
        _make_again(conn, ws, {f.name, *follow})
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


def _add(conn: Connection, ws: str, name: str, code: str, examples: list, user: dict, deleted: bool = False, steps: Steps | None = None) -> int:
    last = conn.execute(sa.select(sa.func.max(C.c.version)).where(C.c.workspace_id == ws, C.c.name == name)).scalar() or 0
    fid = T.new_id("fn")
    conn.execute(C.insert().values(id=fid, workspace_id=ws, name=name, version=last + 1, code=code, examples=examples,
                                   deleted=deleted, created_by=user["email"], created_at=T.now()))
    if steps:
        conn.execute(S.insert().values(function_id=fid, definition=steps.model_dump(mode="json", exclude_defaults=True)))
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
