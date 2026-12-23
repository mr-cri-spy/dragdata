"""Calculated properties: a value worked out from the other properties of the same object.

A person writes ``amount - paid`` or ``if(due_date < today(), "late", "on time")``. The text is read by the small
parser below and never run as code: it knows the operators and the functions listed here, and nothing else. The kind
of each value is checked when the formula is saved, so a date cannot be multiplied by accident.

A calculated value is not stored. It is worked out when it is read, from values that still lead to their source rows,
so it is never out of date and a past day uses the values of that day. Who may not see an input may not see the result.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, DecimalException, localcontext, ROUND_HALF_UP
from typing import Any

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.engine import Connection

from . import db as T
from . import graphops as G
from . import interfaces as I
from .actions import ActionError, _number, _plain, _Strict
from .pipeline import _record_ontology_change
from .visibility import View

NUMBER, TEXT, DATE, YESNO, EMPTY = "number", "text", "date", "yes or no", "empty"
# What a property type is called here, and what the kinds are called as property types.
_KIND = {"integer": NUMBER, "decimal": NUMBER, "date": DATE, "datetime": DATE, "boolean": YESNO}
_TYPE = {NUMBER: "decimal", DATE: "date", YESNO: "boolean", TEXT: "text"}
RESERVED = {"and", "or", "not", "yes", "no", "true", "false", "empty"}  # a property with such a name goes in [brackets]
MAX_LENGTH, MAX_DEPTH, MAX_PER_TYPE = 1000, 40, 30
BIGGEST = Decimal(10) ** 25
_TOKEN = re.compile(r"""\s*(?:(?P<number>\d+(?:\.\d+)?)|(?P<text>"[^"]*"|'[^']*')|\[(?P<quoted>[^\]]+)\]"""
                    r"""|(?P<name>[A-Za-z_]\w*)|(?P<op><=|>=|<>|!=|==|[-+*/()<>=,]))""")


class FormulaError(ActionError):
    pass


Env = tuple[Callable[[str], Any], date]  # how to get a property's value, and which day is today


@dataclass(frozen=True)
class Expr:
    kind: str
    run: Callable[[Env], Any]  # Decimal, str, date, bool, or None where it cannot be known


def _both(f: Callable[[Any, Any], Any], a: Expr, b: Expr) -> Callable[[Env], Any]:
    def run(env: Env) -> Any:
        x, y = a.run(env), b.run(env)
        return None if x is None or y is None else f(x, y)
    return run


def _sized(n: Decimal) -> Decimal | None:
    return n if n.is_finite() and abs(n) < BIGGEST else None


# --------------------------------------------------------------------------- functions
def _need(name: str, args: list[Expr], *kinds: str) -> None:
    if len(args) != len(kinds):
        raise FormulaError(f"{name} takes {len(kinds)} value{'' if len(kinds) == 1 else 's'}, not {len(args)}")
    for a, k in zip(args, kinds):
        if k and a.kind not in (k, EMPTY):
            raise FormulaError(f"{name} needs a {k}, and got a {a.kind}")


def _same(name: str, args: list[Expr]) -> str:
    kinds = {a.kind for a in args} - {EMPTY}
    if len(kinds) > 1:
        raise FormulaError(f"{name} must give one kind of value, not a {' and a '.join(sorted(kinds))}")
    return kinds.pop() if kinds else EMPTY


def _if(args: list[Expr]) -> Expr:
    if len(args) != 3:
        raise FormulaError("if takes a condition, the value when it holds and the value when it does not")
    _need("if", args[:1], YESNO)
    test, yes, no = args

    def run(env: Env) -> Any:
        t = test.run(env)
        return None if t is None else (yes if t else no).run(env)
    return Expr(_same("if", args[1:]), run)


def _first(args: list[Expr]) -> Expr:
    if len(args) < 2:
        raise FormulaError("first takes two or more values, and gives the first that is not empty")
    return Expr(_same("first", args), lambda env: next((v for a in args if (v := a.run(env)) is not None), None))


def _pick(name: str, how: Callable) -> Callable[[list[Expr]], Expr]:
    def make(args: list[Expr]) -> Expr:
        if len(args) < 2:
            raise FormulaError(f"{name} takes two or more values")
        kind = _same(name, args)
        if kind not in (NUMBER, DATE):
            raise FormulaError(f"{name} compares numbers or dates, not a {kind}")

        def run(env: Env) -> Any:
            values = [a.run(env) for a in args]
            return None if None in values else how(values)
        return Expr(kind, run)
    return make


def _round(args: list[Expr]) -> Expr:
    if len(args) == 1:
        args = [*args, Expr(NUMBER, lambda env: Decimal(0))]
    _need("round", args, NUMBER, NUMBER)

    def rounded(x: Decimal, places: Decimal) -> Decimal | None:
        return x.quantize(Decimal(1).scaleb(-int(places)), ROUND_HALF_UP) + 0 if 0 <= places <= 10 else None
    return Expr(NUMBER, _both(rounded, *args))


def _simple(name: str, out: str, f: Callable, *kinds: str) -> Callable[[list[Expr]], Expr]:
    """A function that is empty when any of its values is."""
    def make(args: list[Expr]) -> Expr:
        _need(name, args, *kinds)

        def run(env: Env) -> Any:
            values = [a.run(env) for a in args]
            return None if None in values else f(*values)
        return Expr(out, run)
    return make


def _concat(args: list[Expr]) -> Expr:
    if not args:
        raise FormulaError("concat takes at least one value")
    return Expr(TEXT, lambda env: "".join("" if (v := a.run(env)) is None else say(v) for a in args)[:1000] or None)


def _nth(parts: list[str], n: Decimal) -> str | None:
    return parts[int(n) - 1].strip() or None if 1 <= n <= len(parts) else None


def _is_empty(args: list[Expr]) -> Expr:
    _need("is_empty", args, "")
    return Expr(YESNO, lambda env: args[0].run(env) is None)


def _today(args: list[Expr]) -> Expr:
    _need("today", args)
    return Expr(DATE, lambda env: env[1])


FUNCTIONS: dict[str, tuple[Callable[[list[Expr]], Expr], str, str]] = {
    "if": (_if, "if(condition, value, other value)", "One value or another"),
    "first": (_first, "first(a, b)", "The first value that is not empty"),
    "is_empty": (_is_empty, "is_empty(a)", "Whether there is no value"),
    "round": (_round, "round(number, places)", "A number with fewer decimals"),
    "abs": (_simple("abs", NUMBER, abs, NUMBER), "abs(number)", "The number without its sign"),
    "min": (_pick("min", min), "min(a, b)", "The smallest number or the earliest date"),
    "max": (_pick("max", max), "max(a, b)", "The biggest number or the latest date"),
    "today": (_today, "today()", "The current day"),
    "days_between": (_simple("days_between", NUMBER, lambda a, b: Decimal((b - a).days), DATE, DATE),
                     "days_between(start, end)", "Days from the first date to the second"),
    "year": (_simple("year", NUMBER, lambda d: Decimal(d.year), DATE), "year(date)", "The year of a date"),
    "month": (_simple("month", TEXT, lambda d: f"{d:%Y-%m}", DATE), "month(date)", "The month, such as 2026-04"),
    "concat": (_concat, "concat(a, b)", "Values joined as one text"),
    "lower": (_simple("lower", TEXT, str.lower, TEXT), "lower(text)", "Small letters"),
    "upper": (_simple("upper", TEXT, str.upper, TEXT), "upper(text)", "Capital letters"),
    "contains": (_simple("contains", YESNO, lambda a, b: b.casefold() in a.casefold(), TEXT, TEXT),
                 "contains(text, part)", "Whether a text has another in it"),
    "trim": (_simple("trim", TEXT, lambda a: " ".join(a.split()) or None, TEXT), "trim(text)", "Without spaces at the ends or twice in a row"),
    "replace": (_simple("replace", TEXT, lambda a, old, new: (a.replace(old, new) if old else a)[:1000] or None, TEXT, TEXT, TEXT),
                "replace(text, old, new)", "Another text in place of a part"),
    "part": (_simple("part", TEXT, lambda a, by, n: _nth(a.split(by) if by else [a], n), TEXT, TEXT, NUMBER),
             "part(text, separator, place)", "One part, as in part(\"Pune, India\", \",\", 1)"),
    "number": (_simple("number", NUMBER, lambda a: _number(a), TEXT), "number(text)", "A text such as 1,250 as a number"),
}


# --------------------------------------------------------------------------- the parser
def _plus_days(d: date, n: Decimal) -> date | None:
    try:
        return d + timedelta(days=int(n))
    except OverflowError:
        return None


class _Parser:
    def __init__(self, text: str, kinds: dict[str, str]):
        if len(text) > MAX_LENGTH:
            raise FormulaError(f"A formula can have {MAX_LENGTH} characters")
        self.functions = FUNCTIONS
        self.kinds, self.inputs, self.tokens, self.at, self.depth = kinds, set[str](), list(tokens(text)), 0, 0

    def peek(self, *ops: str) -> str | None:
        kind, value = self.tokens[self.at] if self.at < len(self.tokens) else ("end", "")
        return value.lower() if kind in ("op", "name") and value.lower() in ops else None

    def take(self, *ops: str) -> str | None:
        if (found := self.peek(*ops)) is not None:
            self.at += 1
        return found

    def whole(self) -> Expr:
        out = self.either()
        if self.at < len(self.tokens):
            raise FormulaError(f"Something is missing before {self.tokens[self.at][1]!r}")
        if out.kind == EMPTY:
            raise FormulaError("The formula never gives a value")
        return out

    def either(self) -> Expr:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise FormulaError("The formula has too many parts inside each other")
        out = self.all_of()
        while self.take("or"):
            out = self.join("or", out, self.all_of())
        self.depth -= 1
        return out

    def all_of(self) -> Expr:
        out = self.negated()
        while self.take("and"):
            out = self.join("and", out, self.negated())
        return out

    def join(self, word: str, a: Expr, b: Expr) -> Expr:
        _need(word, [a, b], YESNO, YESNO)
        settles = word == "or"  # one yes settles "or", one no settles "and", even if the other is not known

        def run(env: Env) -> Any:
            x, y = a.run(env), b.run(env)
            return settles if settles in (x, y) else None if None in (x, y) else not settles
        return Expr(YESNO, run)

    def negated(self) -> Expr:
        turns = 0
        while self.take("not"):
            turns += 1
        out = self.compared()
        if turns:
            _need("not", [out], YESNO)
        return Expr(YESNO, lambda env: None if (v := out.run(env)) is None else not v) if turns % 2 else out

    def compared(self) -> Expr:
        a = self.added()
        op = self.take("=", "==", "!=", "<>", "<", "<=", ">", ">=")
        if op is None:
            return a
        b = self.added()
        if EMPTY in (a.kind, b.kind):
            raise FormulaError("Use is_empty(...) to ask whether there is no value")
        kind = _same("A comparison", [a, b])
        if op in ("=", "==", "!=", "<>"):
            def equal(x: Any, y: Any) -> bool:
                return (x.casefold() == y.casefold() if kind == TEXT else x == y) == (op in ("=", "=="))
            return Expr(YESNO, _both(equal, a, b))
        if kind not in (NUMBER, DATE):
            raise FormulaError(f"{op} compares numbers or dates, not a {kind}")
        tests: dict[str, Callable] = {"<": lambda x, y: x < y, "<=": lambda x, y: x <= y, ">": lambda x, y: x > y,
                                      ">=": lambda x, y: x >= y}
        return Expr(YESNO, _both(tests[op], a, b))

    def added(self) -> Expr:
        out = self.multiplied()
        while op := self.take("+", "-"):
            out = self.sum(op, out, self.multiplied())
        return out

    def sum(self, op: str, a: Expr, b: Expr) -> Expr:
        sign = 1 if op == "+" else -1
        if a.kind == DATE and b.kind == NUMBER:
            return Expr(DATE, _both(lambda d, n: _plus_days(d, sign * n), a, b))
        if a.kind == b.kind == DATE and op == "-":
            return Expr(NUMBER, _both(lambda x, y: Decimal((x - y).days), a, b))
        if TEXT in (a.kind, b.kind) and op == "+":
            raise FormulaError("Use concat(a, b) to join texts")
        _need(op, [a, b], NUMBER, NUMBER)
        return Expr(NUMBER, _both(lambda x, y: _sized(x + sign * y), a, b))

    def multiplied(self) -> Expr:
        out = self.signed()
        while op := self.take("*", "/"):
            other = self.signed()
            _need(op, [out, other], NUMBER, NUMBER)
            out = Expr(NUMBER, _both((lambda x, y: _sized(x * y)) if op == "*" else
                                     (lambda x, y: _sized(x / y) if y else None), out, other))
        return out

    def signed(self) -> Expr:
        minus = 0
        while self.take("-"):
            minus += 1
        out = self.single()
        if minus:
            _need("-", [out], NUMBER)
        return Expr(NUMBER, lambda env: None if (v := out.run(env)) is None else -v) if minus % 2 else out

    def single(self) -> Expr:
        if self.at >= len(self.tokens):
            raise FormulaError("The formula stops too early")
        kind, value = self.tokens[self.at]
        self.at += 1
        if kind == "number":
            n = Decimal(value)
            return Expr(NUMBER, lambda env: n)
        if kind == "text":
            return Expr(TEXT, lambda env: value)
        if kind == "name" and self.take("("):
            return self.call(value)
        if kind == "name" and value.lower() in ("yes", "no", "true", "false") and value not in self.kinds:
            sure = value.lower() in ("yes", "true")
            return Expr(YESNO, lambda env: sure)
        if kind == "name" and value.lower() == "empty" and value not in self.kinds:
            return Expr(EMPTY, lambda env: None)
        if kind in ("name", "quoted"):
            if value not in self.kinds:
                near = next((k for k in self.kinds if k.casefold() == value.casefold()), None)
                raise FormulaError(f"There is no property {value!r}" + (f". Did you mean {near}?" if near else ""))
            self.inputs.add(value)
            return Expr(self.kinds[value], lambda env: env[0](value))
        if value == "(":
            out = self.either()
            self.close()
            return out
        raise FormulaError(f"Something is missing before {value!r}")

    def call(self, name: str) -> Expr:
        found = self.functions.get(name.lower())
        if found is None:
            raise FormulaError(f"There is no function {name!r}. You can use {', '.join(FUNCTIONS)}")
        args: list[Expr] = []
        if not self.peek(")"):
            args.append(self.either())
            while self.take(","):
                args.append(self.either())
        self.close()
        return found[0](args)

    def close(self) -> None:
        if not self.take(")"):
            raise FormulaError("A closing bracket is missing")


def tokens(text: str) -> Iterable[tuple[str, str]]:
    at = 0
    while text[at:].strip():
        m = _TOKEN.match(text, at)
        if m is None:
            raise FormulaError(f"{text[at:].strip()[0]!r} cannot be read here")
        kind = str(m.lastgroup)
        yield kind, m[kind][1:-1] if kind == "text" else m[kind].strip()
        at = m.end()


def say(v: Any) -> str:
    return format(v.normalize(), "f") if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else \
        ("yes" if v else "no") if isinstance(v, bool) else str(v)


# --------------------------------------------------------------------------- one object type
def _typed(kind: str, v: Any) -> Any:
    """A stored value as the formula uses it, or None if it is not of the kind its property says."""
    if v in (None, "") or isinstance(v, (list, dict)):
        return None
    if kind == NUMBER:
        return _number(v)
    if kind == DATE:
        try:
            return date.fromisoformat(str(v)[:10])
        except ValueError:
            return None
    if kind == YESNO:
        return v if isinstance(v, bool) else {"true": True, "yes": True, "false": False, "no": False}.get(str(v).strip().lower())
    return str(v)


def _shown(v: Any) -> Any:
    if isinstance(v, Decimal) and v.as_tuple().exponent < -10:
        with localcontext(prec=MAX_LENGTH + 20):  # a number written in a formula can be as long as the formula
            v = round(v, 10)  # a third has no end, and ten decimals fit in a number
    return _plain(v) if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else v


@dataclass
class Calculated:
    """The formulas of one object type, ready to use. One that no longer fits its type is in ``problems`` instead."""
    kinds: dict[str, str] = field(default_factory=dict)  # stored property -> kind
    ready: dict[str, Expr] = field(default_factory=dict)
    needs: dict[str, set[str]] = field(default_factory=dict)  # formula -> the stored properties behind it, usable or not
    problems: dict[str, str] = field(default_factory=dict)
    uses: dict[str, set[str]] = field(default_factory=dict)  # formula -> every other formula behind it

    @property
    def properties(self) -> list[dict]:
        return [{"name": n, "type": _TYPE[e.kind], "calculated": True} for n, e in self.ready.items()]

    def behind(self, prop: str) -> set[str]:
        """The stored properties that ``prop`` tells something about."""
        return self.needs.get(prop, {prop})

    def values(self, props: dict, names: Iterable[str], today: date) -> dict[str, Any]:
        """The named formulas over one object's stored values, as plain values."""
        done: dict[str, Any] = {}

        def get(name: str) -> Any:
            if name in done:
                return done[name]
            if (e := self.ready.get(name)) is None:
                return _typed(self.kinds.get(name, TEXT), props.get(name))
            try:
                done[name] = e.run((get, today))
            except (DecimalException, OverflowError):
                done[name] = None
            return done[name]
        names = [n for n in names if n in self.ready]
        wanted = set(names).union(*(self.uses.get(n, ()) for n in names))
        for n in self.ready:  # those that others use come first, so that a chain of formulas never runs inside itself
            if n in wanted:
                get(n)
        return {n: _shown(done[n]) for n in names}


def build(properties: list[dict], formulas: dict[str, str]) -> Calculated:
    """Read every formula of a type, those that others use first."""
    out = Calculated({p["name"]: _KIND.get(p.get("type") or "", TEXT) for p in properties})
    stored, named = set(out.kinds), {n: _names(text) for n, text in formulas.items()}
    # A name stays the formula's even if a file brings a property called the same. Otherwise the ones that use it
    # would go on with other values and nobody would be told.
    words = {n: found & (formulas.keys() - {n}) for n, found in named.items()}
    for n in formulas:
        behind, new = {n}, {n}
        while new := {w for x in new for w in words[x]} - behind:
            behind |= new
        out.uses[n] = behind - {n}
        out.needs[n] = {p for x in behind for p in named[x] if p in stored and p not in formulas}

    def work(name: str, path: tuple[str, ...]) -> None:
        if name in out.ready or name in out.problems:
            return
        if name in stored:
            out.problems[name] = f"The files now have a property called {name} too. Rename that property, or delete this formula and make it again under another name"
            return
        kinds = {k: v for k, v in out.kinds.items() if k in stored}
        for other in sorted(words[name]):
            if other in path:
                out.problems[name] = f"{name} and {other} use each other"
                return
            work(other, (*path, name, other))
            if other not in out.ready:
                out.problems.setdefault(name, f"It uses {other}, which needs attention: {out.problems[other]}")
                return
            kinds[other] = out.ready[other].kind
        try:
            p = _Parser(formulas[name], kinds)
            expr = p.whole()
        except FormulaError as exc:
            out.problems[name] = str(exc)
            return
        out.ready[name] = expr
    for n in formulas:
        work(n, (n,))
    return out


def _names(text: str) -> set[str]:
    """The properties and formulas that a formula names."""
    try:
        found = [*tokens(text), ("end", "")]
    except FormulaError:
        return set()
    return {v for (kind, v), after in zip(found, found[1:]) if kind == "quoted" or (kind == "name" and after != ("op", "("))}


class FormulaBody(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    formula: str = Field(min_length=1, max_length=MAX_LENGTH)
    description: str = Field(default="", max_length=300)


F = T.calculated_properties


def _type(conn: Connection, ws: str, type_id: str, change: bool = False) -> dict:
    if change:  # a rename and a change of a formula wait for each other, and so do two formulas
        c = T.object_types.c
        conn.execute(sa.select(c.id).where(c.workspace_id == ws, c.id == type_id).with_for_update(key_share=True)).all()
    t = G._type_map(conn, ws).get(type_id)
    if t is None or t["status"] == "rejected":
        raise FormulaError("Object type not found", 404)
    return t


def _texts(conn: Connection, ws: str, type_id: str) -> dict[str, str]:
    return {r.name: r.formula for r in conn.execute(sa.select(F.c.name, F.c.formula).where(
        F.c.workspace_id == ws, F.c.object_type_id == type_id).order_by(F.c.created_at, F.c.name))}


def target(conn: Connection, ws: str, ident: str) -> I.Target | None:
    """What a metric or rule is about. An object type also has its calculated properties, an interface does not."""
    t = I.target(conn, ws, ident)
    if t and not t.is_interface and (texts := _texts(conn, ws, ident)):
        t.calculated = build(t.properties, texts)
        t.properties = [*t.properties, *t.calculated.properties]
    return t


def listed(conn: Connection, ws: str) -> dict[str, list[dict]]:
    """Every formula by object type, with what kind of value it gives or why it cannot be used."""
    rows = conn.execute(sa.select(F).where(F.c.workspace_id == ws).order_by(F.c.created_at, F.c.name)).mappings().all()
    types, out = G._type_map(conn, ws) if rows else {}, {}
    for tid in dict.fromkeys(r["object_type_id"] for r in rows):
        mine = [r for r in rows if r["object_type_id"] == tid]
        made = build(types[tid]["properties"], {r["name"]: r["formula"] for r in mine})
        out[tid] = [{"name": r["name"], "formula": r["formula"], "description": r["description"],
                     "type": _TYPE[made.ready[r["name"]].kind] if r["name"] in made.ready else None,
                     "reads": sorted(made.needs.get(r["name"], ())), "problem": made.problems.get(r["name"])} for r in mine]
    return out


def on_object(conn: Connection, ws: str, detail: dict, view: View) -> list[dict]:
    """The calculated values of one object for one reader. ``detail`` is what ``graphops.object_detail`` gives them."""
    o, tid = detail["object"], detail["type"]["id"]
    texts = {} if o["stub"] else _texts(conn, ws, tid)
    if not texts:
        return []
    made = build(detail["type"]["properties"], texts)
    seen = [n for n in made.ready if not any(view.hides(tid, p) for p in made.needs[n])]
    values = made.values(o["properties"], seen, T.now().date())
    return [{"name": n, "value": values[n], "type": _TYPE[made.ready[n].kind], "formula": texts[n], "reads": sorted(made.needs[n])}
            for n in seen]


# --------------------------------------------------------------------------- changes
def _checked(t: dict, texts: dict[str, str], body: FormulaBody) -> Calculated:
    if any(p["name"].casefold() == body.name.casefold() for p in t["properties"]):
        raise FormulaError(f"{t['name']} already has a property {body.name}", 409)
    if any(n.casefold() == body.name.casefold() and n != body.name for n in texts):
        raise FormulaError("Another formula has this name in other capitals", 409)
    if body.name in _names(body.formula):
        raise FormulaError("A formula cannot use itself")
    made = build(t["properties"], {**texts, body.name: body.formula})
    if why := made.problems.get(body.name):
        raise FormulaError(why)
    before = build(t["properties"], texts)
    for n, why in made.problems.items():
        if n not in before.problems:
            raise FormulaError(f"{n} uses it and would stop working: {why}", 409)
    return made


def preview(conn: Connection, ws: str, type_id: str, body: FormulaBody, view: View) -> dict:
    """What the formula gives on real objects, before it is saved."""
    t = _type(conn, ws, type_id)
    made = _checked(t, _texts(conn, ws, type_id), body)
    if any(view.hides(type_id, p) for p in made.needs[body.name]):
        raise FormulaError("It uses a property that is hidden from your role", 403)
    o, today = T.objects, T.now().date()
    shown, empty, total = [], 0, 0
    for r in conn.execute(sa.select(o.c.id, o.c.title, o.c.properties).where(
            o.c.workspace_id == ws, o.c.object_type_id == type_id, o.c.status == "active", o.c.is_stub.is_(False))
            .order_by(o.c.title, o.c.id).limit(1000)):
        v = made.values(r.properties or {}, [body.name], today)[body.name]
        total, empty = total + 1, empty + (v is None)
        if len(shown) < 5:
            shown.append({"id": r.id, "title": r.title, "value": v})
    return {"type": _TYPE[made.ready[body.name].kind], "reads": sorted(made.needs[body.name]), "looked_at": total, "empty": empty,
            "objects": shown}


def save(conn: Connection, ws: str, type_id: str, body: FormulaBody, view: View, user: dict) -> None:
    t, texts = _type(conn, ws, type_id, change=True), _texts(conn, ws, type_id)
    made = _checked(t, texts, body)
    if any(view.hides(type_id, p) for p in made.needs[body.name]):
        raise FormulaError("It uses a property that is hidden from your role", 403)
    if body.name in texts:
        conn.execute(F.update().where(F.c.workspace_id == ws, F.c.object_type_id == type_id, F.c.name == body.name).values(
            formula=body.formula, description=body.description, updated_at=T.now()))
    else:
        if len(texts) >= MAX_PER_TYPE:
            raise FormulaError(f"An object type can have {MAX_PER_TYPE} formulas", 409)
        conn.execute(F.insert().values(
            id=T.new_id("cp"), workspace_id=ws, object_type_id=type_id, name=body.name, formula=body.formula,
            description=body.description, created_by=user["id"], created_at=T.now(), updated_at=T.now()))
    _record_ontology_change(conn, ws, {"op": f"{'update' if body.name in texts else 'create'}_formula", "type": t["name"],
                                       "name": body.name, "formula": body.formula}, actor=user["email"])


def delete(conn: Connection, ws: str, type_id: str, name: str, user: dict) -> None:
    t, texts = _type(conn, ws, type_id, change=True), _texts(conn, ws, type_id)
    if name not in texts:
        raise FormulaError("Formula not found", 404)
    if other := next((n for n, text in texts.items() if n != name and name in _names(text)), None):
        raise FormulaError(f"{other} uses {name}. Change or delete that one first", 409)
    m = T.measures.c
    for r in conn.execute(sa.select(m.title, m.definition).where(m.workspace_id == ws, m.object_type_id == type_id).order_by(m.title)):
        d = r.definition
        if name in (d.get("property"), d.get("times"), d.get("group_by"), *(c.get("property") for c in d.get("conditions", []))):
            raise FormulaError(f"{r.title} uses {name}. Change or delete that one first", 409)
    conn.execute(F.delete().where(F.c.workspace_id == ws, F.c.object_type_id == type_id, F.c.name == name))
    _record_ontology_change(conn, ws, {"op": "delete_formula", "type": t["name"], "name": name}, actor=user["email"])


def renamed(conn: Connection, ws: str, type_id: str, old: str, new: str) -> list[str]:
    """Write the new name of a property into the formulas that use it. Returns their names."""
    changed, written = [], f"[{new}]" if new.lower() in RESERVED else new
    for name, text in _texts(conn, ws, type_id).items():
        if old not in _names(text):
            continue
        out, at = "", 0
        while m := _TOKEN.match(text, at):
            is_call = m.lastgroup == "name" and text[m.end():].lstrip().startswith("(")
            if m.lastgroup in ("name", "quoted") and m[m.lastgroup].strip() == old and not is_call:
                out += re.match(r"\s*", m[0])[0] + written  # type: ignore[index]
            else:
                out += m[0]
            at = m.end()
        conn.execute(F.update().where(F.c.workspace_id == ws, F.c.object_type_id == type_id, F.c.name == name).values(
            formula=out + text[at:], updated_at=T.now()))
        changed.append(name)
    return changed

