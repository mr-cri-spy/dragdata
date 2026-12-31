"""Calculated properties: a value worked out from the other properties of the same object, or of the records linked to it.

A person writes ``amount - paid`` or ``if(due_date < today(), "late", "on time")``. The text is read by the small
parser below and never run as code: it knows the operators and the functions listed here, and nothing else. The kind
of each value is checked when the formula is saved, so a date cannot be multiplied by accident.

A calculated value is not stored. It is worked out when it is read, from values that still lead to their source rows,
so it is never out of date and a past day uses the values of that day. Who may not see an input may not see the result.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Context, Decimal, DecimalException, localcontext, ROUND_HALF_UP
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.engine import Connection

from . import code_functions as CF
from . import db as T
from . import graphops as G
from . import interfaces as I
from . import linked as L
from . import areas, lists, places, series
from .actions import ActionError, _number, _plain, _Strict
from .pipeline import _record_ontology_change
from .row_limits import Rows
from .visibility import View

if TYPE_CHECKING:
    from .this_record import Asked

NUMBER, TEXT, DATE, YESNO, EMPTY = "number", "text", "date", "yes or no", "empty"
# What a property type is called here, and what the kinds are called as property types.
_KIND = {"integer": NUMBER, "decimal": NUMBER, "date": DATE, "datetime": DATE, "boolean": YESNO}
TYPES = {NUMBER: "decimal", DATE: "date", YESNO: "boolean", TEXT: "text", series.KIND: series.TYPE}
RESERVED = {"and", "or", "not", "yes", "no", "true", "false", "empty"}  # a property with such a name goes in [brackets]
MAX_LENGTH, MAX_DEPTH, MAX_PER_TYPE = 1000, 40, 30
BIGGEST = Decimal(10) ** 25
_TOKEN = re.compile(r"""\s*(?:(?P<number>\d+(?:\.\d+)?)|(?P<text>"[^"]*"|'[^']*')|\[(?P<quoted>[^\]]+)\]"""
                    r"""|(?P<name>[A-Za-z_]\w*)|(?P<op><=|>=|<>|!=|==|[-+*/()<>=,]))""")


class FormulaError(ActionError):
    pass


Own = dict[str, tuple[Callable[[list[Any]], Any], str, str]]  # like FUNCTIONS
Asks = Callable[[str], "Asked | None"]  # what a type's formulas need to hand their record to the function of this name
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


def sized(n: Decimal) -> Decimal | None:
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


_WHOLE = "Values over time cannot be used inside a formula. latest(...), average(...) and the others give one value of them"


def _concat(args: list[Expr]) -> Expr:
    if not args:
        raise FormulaError("concat takes at least one value")
    if any(a.kind == series.KIND for a in args):
        raise FormulaError(_WHOLE)
    return Expr(TEXT, lambda env: "".join("" if (v := a.run(env)) is None else say(v) for a in args)[:1000] or None)


def _nth(parts: list[str], n: Decimal) -> str | None:
    return parts[int(n) - 1].strip() or None if 1 <= n <= len(parts) else None


def _is_empty(args: list[Expr]) -> Expr:
    _need("is_empty", args, "")
    return Expr(YESNO, lambda env: args[0].run(env) is None)


def _distance(a: str, b: str) -> Decimal | None:
    p, q = places.point(a), places.point(b)
    return Decimal(str(round(places.km(p, q), 3))) if p and q else None


def _inside(a: str, b: str) -> bool | None:
    return areas.inside(a, b)


def _km2(a: str) -> Decimal | None:
    s = areas.shape(a)
    return Decimal(str(round(n, 6))) if s and (n := areas.km2(s)) is not None else None


def _length(a: str) -> Decimal | None:
    s = areas.shape(a)
    return Decimal(str(round(areas.length(s), 3))) if s else None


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
    "distance": (_simple("distance", NUMBER, _distance, TEXT, TEXT), "distance(place, place)", "Kilometres between two places, such as 19.076, 72.8777"),
    "inside": (_simple("inside", YESNO, _inside, TEXT, TEXT), "inside(place, area)", "Whether a place or an area is inside another area"),
    "area_km2": (_simple("area_km2", NUMBER, _km2, TEXT), "area_km2(area)", "Square kilometres of an area"),
    "length_km": (_simple("length_km", NUMBER, _length, TEXT), "length_km(line)", "Kilometres along a line, or around an area"),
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
    def __init__(self, text: str, kinds: dict[str, str], ways: Callable[[str], L.Way] | None = None, own: Own | None = None,
                 asks: Asks | None = None):
        if len(text) > MAX_LENGTH:
            raise FormulaError(f"A formula can have {MAX_LENGTH} characters")
        self.functions = {**FUNCTIONS, **(own or {})}
        self.kinds, self.inputs, self.tokens, self.at, self.depth = kinds, set[str](), list(tokens(text)), 0, 0
        self.ways, self.linked, self.within = ways, [], None  # type: tuple[Any, list[L.Linked | Asked], L.Way | None]
        self.asks = asks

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
        if out.kind.startswith(CF.P.list_of("")):
            raise FormulaError(f"This gives a {out.kind}, and a formula gives one value. Hand the list to another function in code, or let an action write it on linked records")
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
        return Expr(NUMBER, _both(lambda x, y: sized(x + sign * y), a, b))

    def multiplied(self) -> Expr:
        out = self.signed()
        while op := self.take("*", "/"):
            other = self.signed()
            _need(op, [out, other], NUMBER, NUMBER)
            out = Expr(NUMBER, _both((lambda x, y: sized(x * y)) if op == "*" else
                                     (lambda x, y: sized(x / y) if y else None), out, other))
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
            if value not in self.kinds and self.within:
                raise FormulaError(self.not_linked(value, self.within))
            if value not in self.kinds:
                near = next((k for k in self.kinds if k.casefold() == value.casefold()), None)
                if value.lower() == "this" and not near:
                    raise FormulaError("this is the whole record, which can only be handed to a function in code that reads records, as in owes(this)")
                raise FormulaError(f"There is no property {value!r}" + (f". Did you mean {near}?" if near else ""))
            if self.kinds[value] == series.KIND:
                raise FormulaError(_WHOLE)
            self.inputs.add(value)
            return Expr(self.kinds[value], lambda env: env[0](value))
        if value == "(":
            out = self.either()
            self.close()
            return out
        raise FormulaError(f"Something is missing before {value!r}")

    def call(self, name: str) -> Expr:
        if name.lower() == "list":
            raise FormulaError("list(...) can only be handed to a function in code, as in late_fees(list(Invoice, amount))")
        if name.lower() in L.LATER and name.lower() in self.functions:  # one from before these words meant something
            raise FormulaError(f"{name.lower()} is about linked records now, and a function in code here has the same name. Give that function another name")
        if name.lower() in L.FUNCTIONS:
            return self.over_linked(name.lower())
        found = self.functions.get(name.lower())
        if found is None and self.asks and (asked := self.asks(name.lower())):
            return self.on_this(asked)
        if found is None:
            raise FormulaError(f"There is no function {name!r}. You can use {', '.join([*self.functions, *(L.FUNCTIONS if self.ways else ())])}")
        in_code = name.lower() not in FUNCTIONS
        args: list[Expr] = []
        if not self.peek(")"):
            args.append(self.handed(in_code))
            while self.take(","):
                args.append(self.handed(in_code))
        self.close()
        return found[0](args)

    def on_this(self, asked: Asked) -> Expr:
        """``late_fee(this, 30)``: a function in code that reads records, starting at the one that the formula belongs to."""
        f = asked.f
        if self.within:
            raise FormulaError(f"{f.name} reads records, so it cannot be used about linked ones. Give {self.within.type_name} a formula with it, and use that one here")
        record = CF.P.record_of(next(iter(asked.types.values())))
        args: list[Expr] = []
        while not self.peek(")"):
            if args and not self.take(","):
                break
            if len(args) < len(f.inputs) and f.inputs[len(args)][1].endswith(CF.P.RECORD) and self.tokens[self.at:self.at + 1] == [("name", "this")]:
                self.at += 1
                args.append(Expr(record, lambda env: "this"))
            else:
                args.append(self.handed(True))
        self.close()
        CF.fits(f, args)
        self.linked.append(asked)

        def run(env: Env) -> Any:
            ask = env[0](asked.key)
            return None if ask is None else ask([a.run(env) for a in args], env[1])
        return Expr(f.gives, run)

    def handed(self, in_code: bool) -> Expr:
        """One value for a function. One in code can also get a list of linked values, and nothing else can."""
        if in_code and self.peek("list") and self.tokens[self.at + 1:self.at + 2] == [("op", "(")]:
            self.at += 2
            return self.over_linked("list")
        return self.either()

    def over_linked(self, how: str) -> Expr:
        """``total(Invoice, amount, due < today())``: what follows the first word is about each linked record."""
        if self.within:
            raise FormulaError(f"{how}(...) cannot be used inside another one. Give the linked type a formula, or combine the tables")
        if self.ways is None:
            raise FormulaError(f"{how}(...) is about linked records, which only a formula of an object type has")
        start = self.at
        kind, word = self.tokens[self.at] if self.at < len(self.tokens) else ("end", "")
        if kind not in ("name", "quoted", "text"):
            raise FormulaError(f"{how} needs to know which linked records, as in {L.FUNCTIONS[how][0]}")
        self.at += 1
        way = self.ways(word)
        kinds, inputs, args = self.kinds, self.inputs, list[Expr]()
        self.kinds, self.inputs, self.within = way.calculated.all_kinds, set(), way
        timed, at = how in series.TIMED, None  # type: bool, Expr | str | None
        if timed and self.take(","):
            first = self.at
            when = self.either()
            if when.kind != DATE:
                raise FormulaError(f"{how} needs a date first, as in {L.FUNCTIONS[how][0]}, and got a {when.kind}")
            alone = self.tokens[first][1] if self.at == first + 1 else ""
            at = alone if alone in way.calculated.kinds and alone not in way.calculated.ready else when
        while self.take(","):
            args.append(self.either())
        self.close()
        names, self.kinds, self.inputs, self.within = self.inputs, kinds, inputs, None
        only = args.pop() if len(args) == (1 if how == "count" else 2) else None
        value = args.pop() if args and how != "count" else None
        if args or (value is None and how != "count") or timed and at is None:
            raise FormulaError(f"Write it as {L.FUNCTIONS[how][0]}")
        if only:
            _need(f"The condition of {how}", [only], YESNO)
        if value and how in ("total", "average", "series"):
            _need(how, [value], NUMBER)
        elif value and value.kind == EMPTY:
            raise FormulaError(f"{how} needs a value of each record")
        elif value and how in ("different", "values_of") and value.kind.startswith("list of "):
            raise FormulaError(f"{how} needs one value of each record, not a {value.kind}")
        elif value and how in ("total", "average", "smallest", "largest", "series") and value.kind not in (NUMBER, DATE):
            raise FormulaError(f"{how} needs a number or a date, not a {value.kind}")
        key = "\0" + repr((how, way.link_type_id, way.own, self.tokens[start:self.at]))  # the same words give the same value
        self.linked.append(L.Linked(key, how, way, value, only, frozenset(names), at))
        gives = {"series": series.KIND, "different": NUMBER, "values_of": TEXT}.get(how) or (
            NUMBER if value is None else CF.P.list_of(value.kind) if how == "list" else value.kind)
        return Expr(gives, lambda env: env[0](key))

    def not_linked(self, name: str, way: L.Way) -> str:
        if name in way.calculated.problems:
            return f"{name} of {way.type_name} cannot be used here: {way.calculated.problems[name]}"
        near = next((k for k in self.kinds if k.casefold() == name.casefold()), None)
        return f"{way.type_name} has no property {name!r}" + (f". Did you mean {near}?" if near else "")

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
    return format(v.normalize(Context(prec=max(len(v.as_tuple().digits), 1))), "f") if isinstance(v, Decimal) else v.isoformat() if isinstance(v, date) else \
        ("yes" if v else "no") if isinstance(v, bool) else str(v)


# --------------------------------------------------------------------------- one object type
def _typed(kind: str, v: Any) -> Any:
    """A stored value as the formula uses it, or None if it is not of the kind its property says."""
    if isinstance(v, list) and kind == TEXT and not any(isinstance(x, list) for x in v):
        return lists.text(v) or None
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


def kind_of(p: dict) -> str:
    """What kind of value a property holds."""
    return _KIND.get(p.get("type") or "", TEXT)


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
    linked: dict[str, list[L.Linked | Asked]] = field(default_factory=dict)  # formula -> what it reads itself from linked records

    @property
    def properties(self) -> list[dict]:
        """Those that hold one value. Values over time are for the page of a record, not to filter, sort or add up by."""
        return [{"name": n, "type": TYPES[e.kind], "calculated": True} for n, e in self.ready.items() if e.kind != series.KIND]

    def behind(self, prop: str) -> set[str]:
        """The stored properties that ``prop`` tells something about."""
        return self.needs.get(prop, {prop})

    @property
    def all_kinds(self) -> dict[str, str]:
        """The stored properties and the formulas that can be used."""
        return {k: v for k, v in self.kinds.items() if k not in self.problems} | {n: e.kind for n, e in self.ready.items()}

    def linked_of(self, names: Iterable[str]) -> dict[str, L.Linked | Asked]:
        """What the named formulas need from linked records, also through each other."""
        return {s.key: s for n in names if n in self.ready for x in (n, *sorted(self.uses.get(n, ()))) for s in self.linked.get(x, ())}

    def pairs(self, prop: str) -> set[tuple[str, str]]:
        """The (type, stored property) pairs of linked records that ``prop`` tells something about."""
        return {p for s in self.linked_of([prop]).values() for p in s.pairs}

    def hidden(self, view: View, type_id: str, prop: str) -> bool:
        return any(view.hides(type_id, p) for p in self.behind(prop)) or any(view.hides(t, p) for t, p in self.pairs(prop))

    def values(self, props: dict, names: Iterable[str], today: date, linked: dict[str, Any] | None = None) -> dict[str, Any]:
        """The named formulas over one object's stored values, as plain values. ``linked`` is what ``linked.load`` found for it."""
        names = [n for n in names if n in self.ready]
        get = self.reader(props, names, today, linked)
        return {n: _shown(get(n)) for n in names}

    def reader(self, props: dict, names: Iterable[str], today: date, linked: dict[str, Any] | None = None) -> Callable[[str], Any]:
        """A way to get any property or formula of one object. ``names`` are the formulas that will be asked for."""
        done: dict[str, Any] = {}

        def get(name: str) -> Any:
            if name in done:
                return done[name]
            if name[:1] == "\0":
                return (linked or {})[name]  # an error if it was not loaded, never a zero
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
        return get


def build(properties: list[dict], formulas: dict[str, str], ways: Callable[[str], L.Way] | None = None, own: Own | None = None,
          asks: Asks | None = None) -> Calculated:
    """Read every formula of a type, those that others use first. ``ways`` finds the linked records that a word stands for,
    ``own`` holds the functions that the workspace wrote in code, and ``asks`` finds those that read the record itself."""
    out = Calculated({p["name"]: kind_of(p) for p in properties})
    stored, named = set(out.kinds), {n: names_in(text) for n, text in formulas.items()}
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
            p = _Parser(formulas[name], kinds, ways, own, asks)
            expr = p.whole()
        except FormulaError as exc:
            out.problems[name] = str(exc)
            return
        out.ready[name], out.linked[name] = expr, p.linked
    for n in formulas:
        work(n, (n,))
    return out


def expression(text: str, kinds: dict[str, str], own: Own | None = None) -> tuple[str, Callable[[dict[str, Any], date], Any]]:
    """A formula over named values that belong to no object type: the kind it gives, and how to work it out."""
    expr = _Parser(text, kinds, None, own).whole()

    def work(values: dict[str, Any], today: date) -> Any:
        try:
            return _shown(expr.run((lambda name: _typed(kinds[name], values.get(name)), today)))
        except (DecimalException, OverflowError):
            return None
    return expr.kind, work


def names_in(text: str) -> set[str]:
    """The properties and formulas of its own type that a formula names."""
    try:
        list(tokens(text))
    except FormulaError:
        return set()
    return {w for _, w, about in _words(text) if about is None}


def _words(text: str) -> Iterator[tuple[re.Match, str, str | None]]:
    """Every property a formula names, with the word for the linked records it belongs to, or None for its own."""
    found, at = [], 0
    while m := _TOKEN.match(text, at):
        found.append(m)
        at = m.end()
    depth, inside, skip = 0, None, -1  # type: int, tuple[str, int] | None, int
    for i, m in enumerate(found):
        op = m["op"]
        depth += (op == "(") - (op == ")")
        if inside and op == ")" and depth == inside[1]:
            inside = None
        if i == skip or m.lastgroup not in ("name", "quoted"):
            continue
        if m["name"] and i + 1 < len(found) and found[i + 1]["op"] == "(":
            if m["name"].lower() in L.FUNCTIONS and i + 2 < len(found) and (which := _word(found[i + 2])):
                inside, skip = (which, depth), i + 2
            continue
        yield m, m[str(m.lastgroup)].strip(), inside and inside[0]


def _word(m: re.Match) -> str | None:
    return m["name"] or m["quoted"] or (m["text"][1:-1] if m["text"] else None)


def _about(text: str) -> list[tuple[re.Match, str]]:
    """The words of a formula that say which linked records it reads."""
    out, found, at = [], [], 0  # type: list, list[re.Match], int
    while m := _TOKEN.match(text, at):
        found.append(m)
        at = m.end()
    for f, bracket, m in zip(found, found[1:], found[2:]):
        if f["name"] and f["name"].lower() in L.FUNCTIONS and bracket["op"] == "(" and (word := _word(m)):
            out.append((m, word.strip()))
    return out


class FormulaBody(_Strict):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,79}$")
    formula: str = Field(min_length=1, max_length=MAX_LENGTH)
    description: str = Field(default="", max_length=300)


F = T.calculated_properties
_ALSO: ContextVar[dict[str, dict[str, str]] | None] = ContextVar("formulas_of_one_question", default=None)


def _lock(conn: Connection, ws: str, ids: Iterable[str]) -> None:
    """A rename and a change of a formula wait for each other, and so do two formulas, also of types that read each other."""
    c = T.object_types.c
    conn.execute(sa.select(c.id).where(c.workspace_id == ws, c.id.in_(sorted(ids))).order_by(c.id).with_for_update(key_share=True)).all()


def _type(conn: Connection, ws: str, type_id: str, change: bool = False, text: str = "") -> dict:
    if change:
        words = {w for _, w in _about(text)}
        reads = {e.type_id for w in words for e in [L.find(L.ends(*_maps(conn, ws), type_id), w)] if isinstance(e, L.End)}
        _lock(conn, ws, {type_id, *reads})
    t = G._type_map(conn, ws).get(type_id)
    if t is None or t["status"] == "rejected":
        raise FormulaError("Object type not found", 404)
    return t


def _maps(conn: Connection, ws: str) -> tuple[dict[str, dict], list[dict]]:
    return G._type_map(conn, ws), list(G._link_type_map(conn, ws).values())


def _texts(conn: Connection, ws: str, type_id: str) -> dict[str, str]:
    return {r.name: r.formula for r in conn.execute(sa.select(F.c.name, F.c.formula).where(
        F.c.workspace_id == ws, F.c.object_type_id == type_id).order_by(F.c.created_at, F.c.name))}


def _now(conn: Connection, ws: str, type_id: str) -> dict[str, str]:
    """The saved formulas of a type, and those that the question being answered brings."""
    return {**_texts(conn, ws, type_id), **(_ALSO.get() or {}).get(type_id, {})}


class _Code:
    """The functions in code of a workspace, for the formulas of its types."""

    def __init__(self, conn: Connection, ws: str):
        self.conn, self.ws = conn, ws
        self.own, self.ready, self.meter = CF.for_types(conn, ws)
        self.maps: tuple[dict[str, dict], list[dict]] | None = None

    def asks(self, type_id: str) -> Asks:
        def asked(name: str) -> Asked | None:
            f = self.ready.get(name)
            if f is None or not f.on_records:
                return None
            from . import this_record  # it builds on this module
            self.maps = self.maps or _maps(self.conn, self.ws)
            return this_record.reach(f, self.ready, self.meter, *self.maps, type_id)
        return asked


def _ways(conn: Connection, ws: str, type_id: str, instead: dict[str, dict[str, str]] | None = None, far: int = L.FAR,
          code: _Code | None = None) -> Callable[[str], L.Way]:
    """Finds linked records by name. ``instead`` holds formulas to use in place of the saved ones, by type. ``far`` is how many
    links can follow each other, which also ends formulas of two types that read each other."""
    ends: list[L.End] | None = None
    types: dict[str, dict] = {}
    read: dict[str, Calculated] = {}

    def way(word: str) -> L.Way:
        nonlocal ends, types
        if not far:
            raise FormulaError(f"it is more than {L.FAR} links away, or leads back to itself")
        if ends is None:
            types, links = _maps(conn, ws)
            ends = L.ends(types, links, type_id)
        if isinstance(e := L.find(ends, word), str):
            raise FormulaError(e)
        if e.type_id not in read:
            texts = (instead or {}).get(e.type_id)
            read[e.type_id] = build(types[e.type_id]["properties"], _now(conn, ws, e.type_id) if texts is None else texts,
                                    _ways(conn, ws, e.type_id, instead, far - 1, code), code and code.own, code and code.asks(e.type_id))
        return L.Way(e.link_type_id, e.link, e.own, e.type_id, e.type_name, read[e.type_id])
    return way


def _built(conn: Connection, ws: str, type_id: str, properties: list[dict], texts: dict[str, str],
           instead: dict[str, dict[str, str]] | None = None) -> Calculated:
    code = _Code(conn, ws)
    return build(properties, texts, _ways(conn, ws, type_id, instead, code=code), code.own, code.asks(type_id))


@contextmanager
def also(texts: dict[str, dict[str, str]]) -> Iterator[None]:
    """Inside, these formulas stand beside the saved ones of each type. ``worked_out.using`` checks them first."""
    before = _ALSO.set(texts)
    try:
        yield
    finally:
        _ALSO.reset(before)


def called(text: str) -> set[str]:
    """The names in a formula that are followed by a bracket, in small letters."""
    try:
        found = list(tokens(text))
    except FormulaError:
        return set()
    return {word.lower() for (kind, word), after in zip(found, found[1:]) if kind == "name" and after == ("op", "(")}


def own_functions(conn: Connection, ws: str) -> set[str]:
    """The functions in code that a formula can use here."""
    code = _Code(conn, ws)
    return {*code.own, *code.ready}


def target(conn: Connection, ws: str, ident: str) -> I.Target | None:
    """What a metric or rule is about. An object type also has its calculated properties, an interface does not."""
    t = I.target(conn, ws, ident)
    if t and not t.is_interface and (texts := _now(conn, ws, ident)):
        t.calculated = _built(conn, ws, ident, t.properties, texts)
        t.properties = [*t.properties, *t.calculated.properties]
    return t


def listed(conn: Connection, ws: str) -> dict[str, list[dict]]:
    """Every formula by object type, with what kind of value it gives or why it cannot be used."""
    rows = conn.execute(sa.select(F).where(F.c.workspace_id == ws).order_by(F.c.created_at, F.c.name)).mappings().all()
    types, out = G._type_map(conn, ws) if rows else {}, {}
    for tid in dict.fromkeys(r["object_type_id"] for r in rows):
        mine = [r for r in rows if r["object_type_id"] == tid]
        made = _built(conn, ws, tid, types[tid]["properties"], {r["name"]: r["formula"] for r in mine})
        out[tid] = [{"name": r["name"], "formula": r["formula"], "description": r["description"],
                     "type": TYPES[made.ready[r["name"]].kind] if r["name"] in made.ready else None,
                     "reads": sorted(made.needs.get(r["name"], ())), "linked": _linked_reads(made, r["name"]), "problem": made.problems.get(r["name"])} for r in mine]
    return out


def _linked_reads(made: Calculated, name: str) -> list[dict]:
    """The types a formula reads over one link or more, with the properties. A plain count reads none."""
    out: dict[str, dict] = {}
    for x in (y for s in made.linked_of([name]).values() for y in s.reach()):
        for tid, called, props in x.by_type():
            out.setdefault(tid, {"type_id": tid, "type": called, "properties": set()})["properties"] |= props
    return [{**x, "properties": sorted(x["properties"])} for x in out.values()]


def troubles(conn: Connection, ws: str) -> dict[str, str]:
    """The formulas that cannot be used, and why."""
    if not conn.execute(sa.select(F.c.id).where(F.c.workspace_id == ws).limit(1)).first():
        return {}
    types = G._type_map(conn, ws)
    return {f"{types[tid]['name']}.{f['name']}": f["problem"] for tid, fs in listed(conn, ws).items() for f in fs if f["problem"]}


def reaching(conn: Connection, ws: str) -> dict[tuple[str, str], set[str]]:
    """The formulas that read linked records, as (type, name), with the types of those records."""
    if not any(_about(text) for text in conn.execute(sa.select(F.c.formula).where(F.c.workspace_id == ws)).scalars()):
        return {}
    return {(tid, f["name"]): {x["type_id"] for x in f["linked"]} for tid, fs in listed(conn, ws).items() for f in fs if f["linked"]}


def on_object(conn: Connection, ws: str, detail: dict, view: View, rows: Rows | None = None) -> list[dict]:
    """The calculated values of one object for one reader. ``detail`` is what ``graphops.object_detail`` gives them."""
    o, tid = detail["object"], detail["type"]["id"]
    texts = {} if o["stub"] else _texts(conn, ws, tid)
    if not texts:
        return []
    made, today = _built(conn, ws, tid, detail["type"]["properties"], texts), T.now().date()
    # Someone who sees only some objects gets no value that others went into.
    seen = [n for n in made.ready if not made.hidden(view, tid, n) and not (rows and rows.limited and made.linked_of([n]))]
    found = L.load(conn, ws, made, seen, today, [o["id"]])
    values = made.values(o["properties"], seen, today, found.of(o["id"]))
    return [{"name": n, "value": values[n], "type": TYPES[made.ready[n].kind], "formula": texts[n], "reads": sorted(made.needs[n]),
             "linked": [x for k, s in made.linked_of([n]).items() for x in (
                 [{"type": s.way.type_name, "records": found.records(o["id"], k)}] if isinstance(s, L.Linked) else found.companies[k].seen(o["id"]))]}
            for n in seen]


# --------------------------------------------------------------------------- changes
def _checked(conn: Connection, ws: str, t: dict, texts: dict[str, str], body: FormulaBody) -> Calculated:
    if any(p["name"].casefold() == body.name.casefold() for p in t["properties"]):
        raise FormulaError(f"{t['name']} already has a property {body.name}", 409)
    if any(n.casefold() == body.name.casefold() and n != body.name for n in texts):
        raise FormulaError("Another formula has this name in other capitals", 409)
    if body.name in names_in(body.formula):
        raise FormulaError("A formula cannot use itself")
    after = {**texts, body.name: body.formula}
    made = _built(conn, ws, t["id"], t["properties"], after, {t["id"]: after})
    if why := made.problems.get(body.name):
        raise FormulaError(why)
    before = _built(conn, ws, t["id"], t["properties"], texts)
    for n, why in made.problems.items():
        if n not in before.problems:
            raise FormulaError(f"{n} uses it and would stop working: {why}", 409)
    if body.name in texts and (broken := _would_break(conn, ws, t["id"], after)):
        raise FormulaError("{} uses it and would stop working: {}".format(*broken), 409)
    return made


def _would_break(conn: Connection, ws: str, type_id: str, after: dict[str, str]) -> tuple[str, str] | None:
    """A formula of another type that works now, and would not if this type had the formulas ``after``."""
    types = G._type_map(conn, ws)
    for tid in conn.execute(sa.select(F.c.object_type_id).where(F.c.workspace_id == ws, F.c.object_type_id != type_id).distinct().order_by(
            F.c.object_type_id)).scalars().all():
        texts = _texts(conn, ws, tid)
        if any(_about(text) for text in texts.values()):
            now = _built(conn, ws, tid, types[tid]["properties"], texts)
            then = _built(conn, ws, tid, types[tid]["properties"], texts, {type_id: after})
            if broken := next((n for n in then.problems if n not in now.problems), None):
                return f"{types[tid]['name']}.{broken}", then.problems[broken]
    return None


def preview(conn: Connection, ws: str, type_id: str, body: FormulaBody, view: View) -> dict:
    """What the formula gives on real objects, before it is saved."""
    t = _type(conn, ws, type_id)
    made = _checked(conn, ws, t, _texts(conn, ws, type_id), body)
    if made.hidden(view, type_id, body.name):
        raise FormulaError("It uses a property that is hidden from your role", 403)
    o, today = T.objects, T.now().date()
    shown, empty, total = [], 0, 0
    tried = conn.execute(sa.select(o.c.id, o.c.title, o.c.properties).where(
        o.c.workspace_id == ws, o.c.object_type_id == type_id, o.c.status == "active", o.c.is_stub.is_(False))
        .order_by(o.c.title, o.c.id).limit(1000)).all()
    found = L.load(conn, ws, made, [body.name], today, [r.id for r in tried])
    for r in tried:
        v = made.values(r.properties or {}, [body.name], today, found.of(r.id))[body.name]
        total, empty = total + 1, empty + (v is None)
        if len(shown) < 5:
            shown.append({"id": r.id, "title": r.title, "value": v})
    return {"type": TYPES[made.ready[body.name].kind], "reads": sorted(made.needs[body.name]), "linked": _linked_reads(made, body.name), "looked_at": total, "empty": empty,
            "why": next((c.why for c in found.companies.values() if c.why), None), "objects": shown}


def save(conn: Connection, ws: str, type_id: str, body: FormulaBody, view: View, user: dict) -> None:
    t, texts = _type(conn, ws, type_id, change=True, text=body.formula), _texts(conn, ws, type_id)
    CF.hold(conn, ws, [body.formula])
    made = _checked(conn, ws, t, texts, body)
    if made.hidden(view, type_id, body.name):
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
    if other := next((n for n, text in texts.items() if n != name and name in names_in(text)), None):
        raise FormulaError(f"{other} uses {name}. Change or delete that one first", 409)
    if broken := _would_break(conn, ws, type_id, {n: text for n, text in texts.items() if n != name}):
        raise FormulaError(f"{broken[0]} uses {name}. Change or delete that one first", 409)
    m = T.measures.c
    for r in conn.execute(sa.select(m.title, m.definition).where(m.workspace_id == ws, m.object_type_id == type_id).order_by(m.title)):
        d = r.definition
        if name in (d.get("property"), d.get("times"), d.get("group_by"), d.get("then_by"), *(c.get("property") for c in d.get("conditions", []))):
            raise FormulaError(f"{r.title} uses {name}. Change or delete that one first", 409)
    conn.execute(F.delete().where(F.c.workspace_id == ws, F.c.object_type_id == type_id, F.c.name == name))
    _record_ontology_change(conn, ws, {"op": "delete_formula", "type": t["name"], "name": name}, actor=user["email"])


def renamed(conn: Connection, ws: str, type_id: str, old: str, new: str) -> list[str]:
    """Write the new name of a property into the formulas that use it, on this type and on those linked to it."""
    name = f"[{new}]" if new.lower() in RESERVED else new

    def spots(tid: str, text: str, ends: list[L.End]) -> list[tuple[re.Match, str]]:
        return [(m, name) for m, w, about in _words(text) if w == old and (
            tid == type_id if about is None else getattr(L.find(ends, about), "type_id", None) == type_id)]
    return _rewritten(conn, ws, type_id, spots)


def type_renamed(conn: Connection, ws: str, type_id: str, new: str) -> list[str]:
    """Write the new name of a type into the formulas that read its records. Called before the type gets it."""
    _lock(conn, ws, [type_id])
    old = G._type_map(conn, ws)[type_id]["name"]

    def spots(tid: str, text: str, ends: list[L.End]) -> list[tuple[re.Match, str]]:
        return [(m, L.written(new)) for m, w in _about(text) if w.casefold() == old.casefold()
                and getattr(L.find(ends, w), "type_id", None) == type_id]
    return _rewritten(conn, ws, type_id, spots)


def _rewritten(conn: Connection, ws: str, type_id: str,
               spots: Callable[[str, str, list[L.End]], list[tuple[re.Match, str]]]) -> list[str]:
    """Replace the words that ``spots`` finds in each formula. Returns the names of the formulas that changed."""
    changed, (types, links) = [], _maps(conn, ws)
    for r in conn.execute(sa.select(F).where(F.c.workspace_id == ws).order_by(F.c.created_at, F.c.name).with_for_update()).all():
        text, out, at = r.formula, "", 0
        for m, word in spots(r.object_type_id, text, L.ends(types, links, r.object_type_id)):
            out += text[at:m.start()] + re.match(r"\s*", m[0])[0] + word  # type: ignore[index]
            at = m.end()
        if at:
            conn.execute(F.update().where(F.c.id == r.id).values(formula=out + text[at:], updated_at=T.now()))
            changed.append(r.name if r.object_type_id == type_id else f"{types[r.object_type_id]['name']}.{r.name}")
    return changed
