"""A small part of Python for the functions that a workspace writes in code.

The text is read with Python's own parser and then run by the interpreter below. It is never given to ``exec`` or
``eval``. What is not listed here does not exist for it: no import, no file, no network, no name of this program and no
attribute besides the few that are named. A function can call another one of the workspace. Every step is counted, and texts and lists have a longest length, so that a
function ends whatever it was asked to do.

A function can also work on records: read their properties, follow their links, search for others and say what has to
change. It reaches them only through a ``World`` that the caller hands over, see ``by_function``.

A third kind works on whole tables, as a step of a combined table: it takes rows and gives rows, see ``combine``. Each row
it makes says which rows it was made from, and the columns it reads are written in the code, so both can be followed.

Numbers are exact decimals, also those written as 0.1. ``round`` rounds a half away from zero, as the formulas do.
"""
from __future__ import annotations

import ast
import difflib
import operator
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, DecimalException, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from functools import lru_cache, partial
from typing import Any, Protocol, TypeGuard

from .actions import ActionError

NUMBER, TEXT, DATE, YESNO = "number", "text", "date", "yes or no"
KINDS = {"number": NUMBER, "text": TEXT, "date": DATE, "yesno": YESNO}  # how an input is written -> what it is
MAX_CODE, MAX_INPUTS, MAX_TEXT, MAX_LIST, MAX_DEPTH = 4_000, 10, 4_000, 1_000, 40
MAX_READABLE = 5  # types that a model may look up for one question
MAX_CALLABLE = 5  # functions that it may call for it, and as many that say what to change
DOES = -1  # in ``Function.calls``: a model decides whether this one is run, and it says what to change
LOOK_UP = "look_up"  # what the model calls its search, so no function that it calls can have this name
MAX_NAME = 80
FAR = 5  # functions that call each other, one inside the other
STEPS = 20_000  # for one call
STEPS_ON_RECORDS = 200_000  # the same for a function that works on records, which runs once and not for each object
RECORD = " record"  # how the kind of an input or an answer ends that is a record of a type
ROWS = "rows"  # what a function takes and gives that works on whole tables
STEPS_ON_TABLES = 10_000_000  # for one that works on whole tables, once for all their rows
MAX_TABLE_CODE, MAX_ROWS = 8_000, 150_000  # the same limits for it, where a list can hold a whole table
CHANGES = "changes"  # what a function gives that says what has to change
STEPS_TOGETHER = 20_000_000  # for everything that is worked out in one go
BIGGEST = Decimal(10) ** 25
SMALLEST = -60  # with more zeros than this behind the point a number is 0: written out it could fill the memory


class CodeError(ActionError):
    """What is wrong with a function, or with what it did. ``line`` is where."""

    def __init__(self, text: str, line: int | None = None):
        super().__init__(f"Line {line}: {text}" if line else text)
        self.line = line


@dataclass(frozen=True)
class Record:
    """An object of the workspace, or one that the function has just asked to create."""
    id: str
    type_id: str = field(compare=False)
    title: str = field(compare=False)


class Reads(Protocol):
    """The columns of one table, for the rows it has."""
    def read(self, row: Row, name: str) -> Any: ...


@dataclass(frozen=True, eq=False, slots=True)
class Row:
    """A row of a table that the function works on."""
    table: Reads
    cells: Mapping[str, Any]


@dataclass(frozen=True, eq=False, slots=True)
class NewRow:
    """A row that the function made, from which ones, and which one it is a copy of."""
    values: dict[str, Any]
    made_from: tuple[Row, ...]
    copied: bool


@dataclass(frozen=True, eq=False, slots=True)
class Usable:
    """A function that a model may call by itself: which one, and the way to work it out as a part of the run that asks the model."""
    function: Function
    work: Callable[[list[Any]], Any]


class World(Protocol):
    """The records that a function can reach. Every method refuses with an ``ActionError``."""
    def read(self, record: Record, name: str) -> Any: ...
    def linked(self, record: Record, word: str) -> list[Record]: ...
    def find(self, type_name: str, values: dict[str, Any]) -> list[Record]: ...
    def ask_system(self, name: str, values: dict[str, Any]) -> Any: ...
    def ask_model(self, question: str, gives: Any, values: dict[str, Any], reads: dict[str, tuple[str, ...]], calls: dict[str, Usable],
                  does: dict[str, Usable]) -> Any: ...
    def create(self, type_name: str, values: dict[str, Any]) -> Record: ...
    def change(self, record: Record, values: dict[str, Any]) -> None: ...
    def link(self, a: Record, b: Record, name: str | None = None) -> None: ...
    def unlink(self, a: Record, b: Record, name: str | None = None) -> None: ...
    def delete(self, record: Record) -> None: ...


class TooMuch(ActionError):
    """All calls together took too long. This stops the page: leaving values out would give a wrong total."""


class Meter:
    """Counts the steps of all calls that are worked out in one go."""

    def __init__(self, left: int = STEPS_TOGETHER):
        self.left = left


@dataclass
class _Run:
    names: dict[str, Any]
    today: date
    left: int = STEPS
    others: Mapping[str, Function] = field(default_factory=dict)  # the functions it can call
    world: World | None = None
    most: int = STEPS
    whole: bool = False  # it works on whole tables
    seen: Callable[[int, Any], None] | None = None  # hears of each value that gets a name, with its line, while an owner tries the function

    @property
    def longest(self) -> int:
        """How many values a list can have."""
        return MAX_ROWS if self.whole else MAX_LIST

    def weigh(self, v: Any) -> Any:
        """``v``, which was just made. With this many steps, long texts and lists that cost only one would fill the memory."""
        if self.whole and isinstance(v, str | list):
            self.spend(len(v) if isinstance(v, list) else len(v) >> 2)
        return v

    def spend(self, n: int) -> None:
        self.left -= n
        if self.left < 0:
            raise CodeError(f"The function takes more than {self.most:,} steps. Is there a loop that does not end?")


Work = Callable[[_Run], Any]


@dataclass(frozen=True)
class Function:
    name: str
    about: str  # its docstring
    inputs: tuple[tuple[str, str, bool], ...]  # name, kind, and whether it also takes a blank
    gives: str
    body: Callable[[_Run], Any]
    gaps: frozenset[str] = frozenset()  # the inputs that are lists in which a value can be blank
    gives_gaps: bool = False  # it gives a list in which a value can be blank
    calls: tuple[tuple[str, int | None, int], ...] = ()  # the other functions in code that it calls, with how many values and on which line. None: a model calls it. ``DOES``: it also changes something
    dated: bool = False  # whether it asks for today itself
    on_records: bool = False  # it reads or changes records, so a formula has to hand it one
    names: tuple[tuple[str, tuple[str, ...], int], ...] = ()  # each type it names, the properties it uses with it, and the line. Without a type where only a run shows which
    links: frozenset[str] = frozenset()  # each link or linked type that it follows or changes. Empty for one that only a run shows
    on_tables: bool = False  # it takes and gives whole tables, so only a step of a combined table can call it
    columns: tuple[tuple[str, int], ...] = ()  # each column that it reads as ``row.column``, and the line
    words: frozenset[str] = frozenset()  # every name in it that can be a column it reads
    writes: tuple[str, ...] = ()  # the columns that its rows get, in the order of the code
    asks: tuple[tuple[str, frozenset[str], int], ...] = ()  # each other system that it asks, with the names of what it fills in, and the line
    model: bool = False  # it asks a language model
    copies: bool = False  # it makes rows that also have the columns of the first table
    shows: tuple[tuple[str, frozenset[str]], ...] = ()  # each function that a model may run to change something, with the types whose records it can look up then

    @property
    def elsewhere(self) -> str:
        """Whom it asks outside DataGram, or nothing. What it gives is then not the same at any time, and each run takes long."""
        return "another system" if self.asks else "a model" if self.model else ""

    @property
    def use(self) -> str:
        return f"{self.name}({', '.join(n for n, _, _ in self.inputs)})"

    def call(self, values: list[Any], today: date, meter: Meter | None = None, others: Mapping[str, Function] | None = None,
             seen: Callable[[int, Any], None] | None = None) -> Any:
        """The answer, or None when a value it needs is blank. Raises ``CodeError`` when the code cannot go on.
        ``others`` are the functions that it was read with, and ``seen`` hears of each value that gets a name."""
        return self._call(_Run({}, today, others=others or {}, seen=seen), values, meter)

    def call_on(self, world: World, values: list[Any], today: date, others: Mapping[str, Function], meter: Meter | None = None,
                seen: Callable[[int, Any], None] | None = None) -> Any:
        """``call`` for a function that works on records. What it wants to change is then in ``world``."""
        return self._call(_Run({}, today, STEPS_ON_RECORDS, others, world, STEPS_ON_RECORDS, seen=seen), values, meter)

    def call_on_tables(self, tables: list[list[Row]], today: date, others: Mapping[str, Function]) -> list[NewRow]:
        """The rows it makes of these tables, which are in the order of its inputs."""
        run = _Run({n: rows for (n, _, _), rows in zip(self.inputs, tables)}, today, STEPS_ON_TABLES, others, None, STEPS_ON_TABLES, True)
        try:
            out = self.body(run)
        except RecursionError as exc:
            raise CodeError("There are too many parts inside each other") from exc
        if not isinstance(out, list):
            raise CodeError(f"It gave {_a(out)}, and it has to give a list of rows")
        if (wrong := next((x for x in out if not isinstance(x, NewRow)), None)) is not None or None in out:
            raise CodeError("Each row it gives has to be made with new_row(...) or copy_row(...)" + (
                "" if isinstance(wrong, Row) else f", and there is {_a(wrong)} in the list"))
        return out

    def _call(self, run: _Run, values: list[Any], meter: Meter | None) -> Any:
        try:
            return self.work(run, values)
        except RecursionError as exc:
            raise CodeError("There are too many parts inside each other") from exc
        finally:
            if meter:
                meter.left -= run.most - run.left + 20
                if meter.left < 0:
                    raise TooMuch("The functions in code take too long on this many records", 409)

    def work(self, run: _Run, values: list[Any]) -> Any:
        """The same as a part of ``run``, which goes on with the steps that this leaves."""
        if any(v is None and not blank or isinstance(v, list | tuple) and None in v and n not in self.gaps
               for v, (n, _, blank) in zip(values, self.inputs)):
            return None
        values = [_number(v) if isinstance(v, Decimal) else [_number(x) if isinstance(x, Decimal) else x for x in v]
                  if isinstance(v, list | tuple) and len(v) <= MAX_LIST else v for v in values]
        for v in values:
            if isinstance(v, list | tuple) and len(v) > MAX_LIST:
                raise CodeError(f"A list can have {MAX_LIST:,} values, and there are {len(v):,}")
            if any(isinstance(x, str) and len(x) > MAX_TEXT for x in (v if isinstance(v, list | tuple) else (v,))):
                raise CodeError(f"A text can have {MAX_TEXT:,} characters here")
        # A list is copied, so that the code can add to its own without changing it for the next one.
        mine = _Run({n: list(v) if isinstance(v, list | tuple) else v for (n, _, _), v in zip(self.inputs, values)},
                    run.today, run.left, run.others, run.world, run.most, run.whole, run.seen)
        try:
            mine.spend(sum(len(v) for v in values if isinstance(v, list | tuple)))
            out = self.body(mine)
        finally:
            run.left = mine.left
        if self.gives == CHANGES:
            return CHANGES
        if isinstance(out, list | tuple) and self.gives.startswith(list_of("")):
            run.spend(len(out))
            if (wrong := next((x for x in out if x is not None and not _is(list_of(_kind(x)), self.gives)), None)) is not None:
                raise CodeError(f"It gave a list with {_a(wrong)} in it, and it is said to give a {self.gives}")
            if None in out and not self.gives_gaps:
                raise CodeError("It gave a list with a blank in it. Say so with | None, as in -> list[number | None]")
            return list(out)
        if out is not None and not _is(_kind(out), self.gives):
            raise CodeError(f"It gave {_a(out)}, and it is said to give a {self.gives}")
        return out


# --------------------------------------------------------------------------- values
def list_of(kind: str) -> str:
    """What an input is that takes a list."""
    return f"list of {kind}"


def _kind(v: Any) -> str:
    return (YESNO if isinstance(v, bool) else NUMBER if isinstance(v, Decimal) else TEXT if isinstance(v, str) else DATE if isinstance(v, date)
            else "nothing" if v is None else "record" if isinstance(v, Record) else "row" if isinstance(v, Row | NewRow) else "list" if isinstance(v, list | tuple) else "table of values")


def record_of(type_name: str) -> str:
    """What an input is that takes a record."""
    return f"{type_name}{RECORD}"


def _is(kind: str, said: str) -> bool:
    """Whether a value is what the function is said to give. Of a record, whoever knows the types checks which one it is."""
    return kind == said or kind in ("record", list_of("record")) and said.endswith(RECORD) and said.startswith(list_of("")) == (kind != "record")


def _a(v: Any) -> str:
    return _kind(v) if v is None else f"a {_kind(v)}"


def _want(v: Any, kind: str, what: str) -> Any:
    if _kind(v) != kind:
        raise CodeError(f"{what} needs a {kind}, and got {_a(v)}")
    return v


def _number(n: Decimal) -> Decimal:
    if not n.is_finite() or abs(n) >= BIGGEST:
        raise CodeError("The number is too big")
    return n if n.adjusted() >= SMALLEST else Decimal(0)


def _whole(v: Any, what: str) -> int:
    n = _want(v, NUMBER, what)
    if n != n.to_integral_value():
        raise CodeError(f"{what} needs a whole number, and got {n}")
    return int(n)


def _text(v: str) -> str:
    if len(v) > MAX_TEXT:
        raise CodeError(f"A text can have {MAX_TEXT:,} characters")
    return v


def _list(v: list, most: int = MAX_LIST) -> list:
    if len(v) > most:
        raise CodeError(f"A list can have {most:,} values")
    return v


def _say(v: Any) -> str:
    """A value as text, the way a person writes it."""
    kind = _kind(v)
    if kind == NUMBER:
        return format(v.normalize() + 0, "f")
    if kind in (TEXT, DATE, YESNO):
        return v if kind == TEXT else v.isoformat() if kind == DATE else "yes" if v else "no"
    if isinstance(v, Record):
        return v.title
    raise CodeError(f"{_a(v)} cannot be made a text".capitalize())


def _days(d: date, n: Decimal, what: str) -> date:
    try:
        return d + timedelta(days=_whole(n, what))
    except OverflowError as exc:
        raise CodeError("There is no such day") from exc


def _divide(x: Decimal, y: Decimal) -> tuple[Decimal, Decimal]:
    """Whole times and rest, rounded down as Python does, also below zero."""
    if not y:
        raise CodeError("It divides by zero")
    times = x // y
    rest = x - times * y
    return (times - 1, rest + y) if rest and (rest < 0) != (y < 0) else (times + 0, rest + 0)


def _calc(op: str, x: Any, y: Any, most: int = MAX_LIST) -> Any:
    a, b = _kind(x), _kind(y)
    if a == b == NUMBER:
        if op == "/" and not y:
            raise CodeError("It divides by zero")
        if op == "**":
            n = _whole(y, "**")
            if not 0 <= n <= 100:
                raise CodeError("The power has to be from 0 to 100")
            return _number(x ** n if n else Decimal(1))
        return _number(x + y if op == "+" else x - y if op == "-" else x * y if op == "*" else x / y if op == "/" else _divide(x, y)[op == "%"])
    if a == DATE and b == NUMBER and op in "+-":
        return _days(x, y if op == "+" else -y, op)
    if a == b == DATE and op == "-":
        return Decimal((x - y).days)
    if a == b == TEXT and op == "+":
        return _text(x + y)
    if a == b == "list" and op == "+":
        return _list([*x, *y], most)
    raise CodeError(f"{op} does not work on {_a(x)} and {_a(y)}")


def _equal(x: Any, y: Any) -> bool:
    if "list" in (_kind(x), _kind(y)) or "table of values" in (_kind(x), _kind(y)):
        raise CodeError("Two lists or tables cannot be compared")
    return _kind(x) == _kind(y) and x == y


def _in(run: _Run, x: Any, y: Any) -> bool:
    if isinstance(y, str):
        return _want(x, TEXT, "in") in y
    if isinstance(y, dict):
        return _key(x) in y
    if isinstance(y, list | tuple):
        run.spend(len(y))
        return any(_equal(x, v) for v in y)
    raise CodeError(f"in does not work on {_a(y)}")


def _order(x: Any, y: Any) -> None:
    if _kind(x) != _kind(y) or _kind(x) not in (NUMBER, DATE, TEXT):
        raise CodeError(f"{_a(x)} and {_a(y)} have no order".capitalize())


def _key(v: Any) -> Any:
    if v is None:
        raise CodeError("A blank cannot be a key. Look first whether there is a value")
    if _kind(v) not in (NUMBER, TEXT, DATE):
        raise CodeError(f"{_a(v)} cannot be a key".capitalize())
    return v


# --------------------------------------------------------------------------- what can be called
def _many(run: _Run, args: tuple, what: str) -> list:
    values = list(args[0]) if len(args) == 1 and isinstance(args[0], list | tuple | dict) else list(args)
    run.spend(len(values))
    return values


def _extreme(how: Callable, what: str) -> Callable:
    def work(run: _Run, *args: Any) -> Any:
        values = _many(run, args, what)
        if not values:
            raise CodeError(f"{what} needs at least one value")
        for v in values:
            _order(values[0], v)
        return how(values)
    return work


def _sum(run: _Run, values: Any) -> Decimal:
    if not isinstance(values, list | tuple):
        raise CodeError("sum needs a list")
    run.spend(len(values))
    return _number(sum((_want(v, NUMBER, "sum") for v in values), Decimal(0)))


def _range(run: _Run, *args: Any) -> list:
    if not 1 <= len(args) <= 3:
        raise CodeError("range takes one to three numbers")
    numbers = [_whole(a, "range") for a in args]
    if len(numbers) == 3 and not numbers[2]:
        raise CodeError("The step of range cannot be zero")
    out = range(*numbers)
    if len(out[:run.longest + 1]) > run.longest:  # its own length can be too long to ask for
        raise CodeError(f"range can give {run.longest:,} numbers")
    run.spend(len(out))
    return [Decimal(n) for n in out]


def _round(run: _Run, n: Any, places: Any = Decimal(0)) -> Decimal:
    p = _whole(places, "round")
    if not 0 <= p <= 10:
        raise CodeError("round keeps 0 to 10 decimals")
    return _want(n, NUMBER, "round").quantize(Decimal(1).scaleb(-p), ROUND_HALF_UP) + 0


def _to_number(run: _Run, v: Any) -> Decimal | None:
    from .actions import _number as read
    if _kind(v) == NUMBER:
        return v
    n = read(_want(v, TEXT, "number"))
    return None if n is None else _number(n)


def _to_date(run: _Run, *args: Any) -> date | None:
    try:
        if len(args) == 3:
            return date(*(_whole(a, "date") for a in args))
        if len(args) == 1:
            return date.fromisoformat(_want(args[0], TEXT, "date")[:10])
    except (ValueError, OverflowError):
        return None
    raise CodeError("date takes a text such as \"2026-12-31\", or a year, a month and a day")


def _sorted(run: _Run, values: Any) -> list:
    """Also of rows, such as those of zip: by the first value of each, and by the next one where those are the same."""
    out = _many(run, (values,), "sorted")
    if out and isinstance(out[0], list | tuple):
        if any(not isinstance(v, list | tuple) or len(v) != len(out[0]) for v in out):
            raise CodeError("sorted needs rows with the same number of values")
        run.spend(len(out) * len(out[0]))
        for v in out:
            for x, y in zip(out[0], v):
                _order(x, y)
    else:
        for v in out:
            _order(out[0], v)
    run.spend(len(out) * 4)
    return sorted(out)


def _sorted_by(run: _Run, values: Any, key: Callable[[Any], Any], backwards: bool) -> list:
    """By what ``key`` gives for each of them. Those for which it gives nothing come last, whichever way it goes."""
    out = [(key(v), v) for v in _many(run, (values,), "sorted")]
    have = [(k, v) for k, v in out if k is not None]
    for k, _ in have:
        _order(have[0][0], k)
    run.spend(len(out) * 4)
    return [v for _, v in sorted(have, key=lambda x: x[0], reverse=backwards)] + [v for k, v in out if k is None]


def _zip(run: _Run, *lists: Any) -> list:
    if any(not isinstance(v, list | tuple) for v in lists):
        raise CodeError("zip needs lists")
    if len({len(v) for v in lists}) != 1:
        raise CodeError("zip needs lists that are as long as each other")
    run.spend(len(lists) * len(lists[0]))
    return [list(row) for row in zip(*lists)]


def _len(run: _Run, v: Any) -> Decimal:
    if not isinstance(v, str | list | tuple | dict):
        raise CodeError(f"len does not work on {_a(v)}")
    return Decimal(len(v))


def _other(run: _Run, name: str, values: list[Any]) -> Any:
    """Another function in code, called by the one that runs."""
    f = run.others[name]
    for v, (n, kind, _) in zip(values, f.inputs):
        if v is None:
            continue
        if isinstance(v, list | tuple) and kind.startswith(list_of("")):
            run.spend(len(v))
            wrong = next((x for x in v if x is not None and list_of(_kind(x)) != kind), None)
            if wrong is not None:
                raise CodeError(f"{n} of {name} is a {kind}, and got {_a(wrong)} in it")
        elif not _is(_kind(v), kind):  # which type of record it has to be was looked at before, see ``looking``
            raise CodeError(f"{n} of {name} is a {kind}, and got {_a(v)}")
    seen, run.seen = run.seen, None  # its lines are not those of the one that is tried
    try:
        return f.work(run, values)
    except CodeError as exc:
        raise CodeError(f"{name} stopped. {exc}") from exc
    finally:
        run.seen = seen


def _to_whole(how: str) -> Callable:
    return lambda run, n: _number(_want(n, NUMBER, "floor or ceil").to_integral_value(how)) + 0


ALIKE_AT = 200  # characters of each text that ``likeness`` looks at


def _likeness(run: _Run, a: Any, b: Any) -> Decimal:
    """How much two texts have in common, from 0 to 1, whatever their capitals, accents and marks."""
    from .duplicates import plain  # not needed by most functions
    x, y = sorted(plain(_want(v, TEXT, "likeness")[:ALIKE_AT])[:ALIKE_AT] for v in (a, b))
    run.spend(len(x) + len(y))
    return Decimal(1) if x == y else round(Decimal(difflib.SequenceMatcher(None, x, y, autojunk=False).ratio()), 4)


def _exp(n: Decimal) -> Decimal:
    """e to the power of n, which turns the sum of a trained model into a chance: ``1 / (1 + exp(-x))``. Below -140 it has more zeros than ``SMALLEST``."""
    return Decimal(0) if n < -140 else _number(min(n, Decimal(100)).exp())


FUNCTIONS: dict[str, tuple[Callable, int, int]] = {  # how it works, and how many values it takes
    "len": (_len, 1, 1), "min": (_extreme(min, "min"), 1, 20), "max": (_extreme(max, "max"), 1, 20), "sum": (_sum, 1, 1),
    "abs": (lambda run, n: abs(_want(n, NUMBER, "abs")), 1, 1), "round": (_round, 1, 2), "range": (_range, 1, 3), "sorted": (_sorted, 1, 1), "zip": (_zip, 2, 10),
    "floor": (_to_whole(ROUND_FLOOR), 1, 1), "ceil": (_to_whole(ROUND_CEILING), 1, 1),
    "str": (lambda run, v: _say(v), 1, 1), "number": (_to_number, 1, 1), "date": (_to_date, 1, 3), "today": (lambda run: run.today, 0, 0), "likeness": (_likeness, 2, 2),
    "exp": (lambda run, n: _exp(_want(n, NUMBER, "exp")), 1, 1)}


def _split(run: _Run, s: str, by: Any = None) -> list:
    if by == "":
        raise CodeError("split needs a text to split at")
    return _list(s.split() if by is None else s.split(_want(by, TEXT, "split")))


def _replace(run: _Run, s: str, old: Any, new: Any) -> str:
    if not _want(old, TEXT, "replace"):
        raise CodeError("replace needs a text to look for")
    if len(s) + s.count(old) * (len(_want(new, TEXT, "replace")) - len(old)) > MAX_TEXT:
        raise CodeError(f"A text can have {MAX_TEXT:,} characters")
    return s.replace(old, new)


def _join(run: _Run, s: str, values: Any) -> str:
    if not isinstance(values, list | tuple):
        raise CodeError("join needs a list")
    run.spend(len(values))
    if sum(len(_want(v, TEXT, "join")) + len(s) for v in values) > MAX_TEXT + len(s):
        raise CodeError(f"A text can have {MAX_TEXT:,} characters")
    return s.join(values)


def _append(run: _Run, values: Any, v: Any) -> None:
    values.append(v)
    _list(values, run.longest)


def _get(run: _Run, values: dict, key: Any, other: Any = None) -> Any:
    return values.get(_key(key), other)


METHODS: dict[str, tuple[type, Callable, int, int]] = {
    "lower": (str, lambda run, s: _text(s.lower()), 0, 0), "upper": (str, lambda run, s: _text(s.upper()), 0, 0),
    "strip": (str, lambda run, s: s.strip(), 0, 0), "split": (str, _split, 0, 1), "replace": (str, _replace, 2, 2), "join": (str, _join, 1, 1),
    "startswith": (str, lambda run, s, t: s.startswith(_want(t, TEXT, "startswith")), 1, 1),
    "endswith": (str, lambda run, s, t: s.endswith(_want(t, TEXT, "endswith")), 1, 1),
    "isdigit": (str, lambda run, s: s.isdigit(), 0, 0), "append": (list, _append, 1, 1), "get": (dict, _get, 1, 2),
    "weekday": (date, lambda run, d: Decimal(d.weekday()), 0, 0)}
OF_A_DATE = ("year", "month", "day")
# What a function that works on records can do besides: how many values each takes before those with a name.
ON_RECORDS = {"find": (1, 2), "ask_system": (1, 1), "ask_model": (1, 1), "create": (1, 2), "change": (1, 2), "link": (2, 3), "unlink": (2, 3), "delete": (1, 1)}
MAKES_A_ROW = ("new_row", "copy_row")  # what one that works on whole tables can do besides
CHANGING = ON_RECORDS.keys() - {"find", "ask_system", "ask_model"}
KNOWN = {*FUNCTIONS, *KINDS, "list"}  # a function or an input with such a name would hide what it means


# --------------------------------------------------------------------------- reading the code
_OPS: dict[type, str] = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%", ast.Pow: "**"}
_BREAK, _CONTINUE = object(), object()


class _Return(tuple):
    """The value of a ``return``, which can be nothing."""


def _weight(*nodes: ast.AST | None) -> int:
    return sum(1 for n in nodes if n for _ in ast.walk(n))


class _Reader:
    """Turns the parsed text into functions that call each other. Everything it does not know, it refuses."""

    def __init__(self, text: str, on_records: bool = False, changes: bool = False, on_tables: bool = False):
        self.text, self.depth, self.loops = text, 0, 0
        self.on_records, self.changes, self.on_tables = on_records, changes, on_tables
        self.columns: list[tuple[str, int]] = []
        self.words: set[str] = set()
        self.writes: dict[str, None] = {}
        self.copies = False
        self.types: list[tuple[str, tuple[str, ...], int]] = []
        self.names: set[str] = set()
        self.links: set[str] = set()
        self.asks: list[tuple[str, frozenset[str], int]] = []
        self.model = False
        self.shows: list[tuple[str, frozenset[str]]] = []
        self.calls: list[tuple[str, int | None, int]] = []
        self.dated = False

    def no(self, node: ast.AST, why: str) -> CodeError:
        return CodeError(why, getattr(node, "lineno", None))

    def at(self, node: ast.AST, work: Work) -> Work:
        """``work``, which says on which line it went wrong."""
        line = getattr(node, "lineno", None)

        def run(r: _Run) -> Any:
            try:
                return work(r)
            except CodeError as exc:
                if exc.line is None:
                    raise CodeError(str(exc), line) from exc
                raise
            except (DecimalException, OverflowError) as exc:
                raise CodeError("The number is too big", line) from exc
        return run

    # ----------------------------------------------------------------- lines
    def block(self, nodes: list[ast.stmt]) -> Work:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.no(nodes[0], "There are too many parts inside each other")
        lines = [self.line(n) for n in nodes]
        self.depth -= 1

        def run(r: _Run) -> Any:
            for work in lines:
                if (out := work(r)) is not None:
                    return out
            return None
        return run

    def line(self, n: ast.stmt) -> Work:
        make = getattr(self, "line_" + type(n).__name__, None)
        if make is None:
            raise self.no(n, f"{_word(n)} cannot be used in a function")
        return self.at(n, make(n))

    def line_Pass(self, n: ast.Pass) -> Work:
        return lambda r: None

    def line_Expr(self, n: ast.Expr) -> Work:
        if isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
            return lambda r: None
        call = n.value.func if isinstance(n.value, ast.Call) else None
        if not (isinstance(call, ast.Attribute) and call.attr == "append" or self.on_records and isinstance(call, ast.Name) and (
                call.id in CHANGING or _lets_it_change(n.value))):
            raise self.no(n, "This line does nothing with what it works out")
        work, w = self.value(n.value), _weight(n)

        def run(r: _Run) -> None:
            r.spend(w)
            work(r)
        return run

    def line_Return(self, n: ast.Return) -> Work:
        if self.changes and n.value:
            raise self.no(n, "It gives changes, so return stands alone here. Say what has to change with change(...) or create(...)")
        work, w = self.value(n.value) if n.value else (lambda r: None), _weight(n)

        def run(r: _Run) -> _Return:
            r.spend(w)
            return _Return((work(r),))
        return run

    def line_Assign(self, n: ast.Assign) -> Work:
        if len(n.targets) != 1:
            raise self.no(n, "Give one name at a time a value")
        work, w = self.value(n.value), _weight(n)
        put, named = self.target(n.targets[0]), isinstance(n.targets[0], ast.Name)

        def run(r: _Run) -> None:
            r.spend(w)
            v = work(r)
            put(r, v)
            if named and r.seen:
                r.seen(n.lineno, v)
        return run

    def line_AugAssign(self, n: ast.AugAssign) -> Work:
        if not isinstance(n.target, ast.Name) or type(n.op) not in _OPS:
            raise self.no(n, "This way to change a value cannot be used here")
        name, op, w = n.target.id, _OPS[type(n.op)], _weight(n)
        if name not in self.names:
            raise self.no(n, f"{name} has no value yet")
        work = self.value(n.value)

        def run(r: _Run) -> None:
            r.spend(w)
            r.names[name] = v = r.weigh(_calc(op, _read(r, name), work(r), r.longest))
            if r.seen:
                r.seen(n.lineno, v)
        return run

    def line_If(self, n: ast.If) -> Work:
        test, yes, no, w = self.value(n.test), self.block(n.body), self.block(n.orelse) if n.orelse else None, _weight(n.test)

        def run(r: _Run) -> Any:
            r.spend(w)
            return yes(r) if test(r) else no(r) if no else None
        return run

    def line_For(self, n: ast.For) -> Work:
        if n.orelse:
            raise self.no(n, "else cannot follow a loop here")
        over, w = self.value(n.iter), _weight(n.iter, n.target)
        put = self.target(n.target)
        body = self.looped(n.body)

        def run(r: _Run) -> Any:
            r.spend(w)
            for v in _each(r, over(r)):
                r.spend(w)
                put(r, v)
                if (out := body(r)) is _BREAK:
                    break
                if out is not None and out is not _CONTINUE:
                    return out
            return None
        return run

    def line_While(self, n: ast.While) -> Work:
        if n.orelse:
            raise self.no(n, "else cannot follow a loop here")
        test, body, w = self.value(n.test), self.looped(n.body), _weight(n.test) + 1

        def run(r: _Run) -> Any:
            while True:
                r.spend(w)
                if not test(r):
                    return None
                if (out := body(r)) is _BREAK:
                    return None
                if out is not None and out is not _CONTINUE:
                    return out
        return run

    def looped(self, nodes: list[ast.stmt]) -> Work:
        self.loops += 1
        out = self.block(nodes)
        self.loops -= 1
        return out

    def line_Break(self, n: ast.stmt) -> Work:
        if not self.loops:
            raise self.no(n, "break and continue belong in a loop")
        out = _BREAK if isinstance(n, ast.Break) else _CONTINUE
        return lambda r: out

    line_Continue = line_Break

    def target(self, n: ast.expr) -> Callable[[_Run, Any], None]:
        if isinstance(n, ast.Name):
            name = self.new_name(n, n.id)

            def put(r: _Run, v: Any) -> None:
                r.names[name] = v
            return put
        if isinstance(n, ast.Tuple) and all(isinstance(e, ast.Name) for e in n.elts):
            names = [self.new_name(e, e.id) for e in n.elts if isinstance(e, ast.Name)]

            def spread(r: _Run, v: Any) -> None:
                if not isinstance(v, list | tuple) or len(v) != len(names):
                    raise CodeError(f"{len(names)} names need {len(names)} values")
                r.names.update(zip(names, v))
            return spread
        if isinstance(n, ast.Subscript) and not isinstance(n.slice, ast.Slice):
            holder, index = self.value(n.value), self.value(n.slice)

            def set_item(r: _Run, v: Any) -> None:
                into, at = holder(r), index(r)
                if isinstance(into, dict):
                    into[_key(at)] = v
                    if len(into) > r.longest:
                        raise CodeError(f"A table can have {r.longest:,} values")
                elif isinstance(into, list):
                    into[_place(into, at)] = v
                else:
                    raise CodeError(_NOT_SET if isinstance(into, Record) else _ROW_NOT_SET if isinstance(into, Row | NewRow) else f"{_a(into)} cannot be changed in part".capitalize())
            return set_item
        if self.on_records and isinstance(n, ast.Attribute):
            raise self.no(n, _NOT_SET)
        if self.on_tables and isinstance(n, ast.Attribute):
            raise self.no(n, _ROW_NOT_SET)
        raise self.no(n, "A value can only be given to a name")

    def new_name(self, n: ast.AST, name: str) -> str:
        if name.startswith("_") or name in KNOWN:
            raise self.no(n, f"{name} cannot be used as a name here")
        self.names.add(name)
        return name

    # ----------------------------------------------------------------- values
    def value(self, n: ast.expr) -> Work:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise self.no(n, "There are too many parts inside each other")
        make = getattr(self, "value_" + type(n).__name__, None)
        if make is None:
            raise self.no(n, f"{_word(n)} cannot be used in a function")
        out = make(n)
        self.depth -= 1
        return out

    def value_Constant(self, n: ast.Constant) -> Work:
        v: Any = n.value
        if isinstance(v, int | float) and not isinstance(v, bool):  # as it is written, so that 0.1 is a tenth
            try:
                v = _number(Decimal((ast.get_source_segment(self.text, n) or "").replace("_", "")))
            except (DecimalException, CodeError) as exc:
                raise self.no(n, "This number cannot be used") from exc
        elif not (v is None or isinstance(v, bool | str)) or (isinstance(v, str) and len(v) > MAX_TEXT):
            raise self.no(n, "This value cannot be used")
        return lambda r: v

    def value_Name(self, n: ast.Name) -> Work:
        name = n.id
        if name not in self.names:
            raise self.no(n, f"{name} is a function: write {name}(...)" if name in FUNCTIONS else f"{name} has no value")
        return lambda r: _read(r, name)

    def value_BinOp(self, n: ast.BinOp) -> Work:
        if type(n.op) not in _OPS:
            raise self.no(n, "This sign cannot be used in a function")
        a, b, op = self.value(n.left), self.value(n.right), _OPS[type(n.op)]
        return lambda r: r.weigh(_calc(op, a(r), b(r), r.longest))

    def value_UnaryOp(self, n: ast.UnaryOp) -> Work:
        a = self.value(n.operand)
        if isinstance(n.op, ast.Not):
            return lambda r: not a(r)
        if isinstance(n.op, ast.USub):
            return lambda r: -_want(a(r), NUMBER, "-")
        raise self.no(n, "This sign cannot be used in a function")

    def value_BoolOp(self, n: ast.BoolOp) -> Work:
        parts, stops = [self.value(v) for v in n.values], isinstance(n.op, ast.Or)

        def run(r: _Run) -> Any:
            v = None
            for p in parts:
                v = p(r)
                if bool(v) == stops:
                    return v
            return v
        return run

    def value_Compare(self, n: ast.Compare) -> Work:
        parts = [self.value(v) for v in (n.left, *n.comparators)]
        tests = [self.test(n, op, other) for op, other in zip(n.ops, n.comparators)]

        def run(r: _Run) -> bool:
            x = parts[0](r)
            for test, p in zip(tests, parts[1:]):
                y = p(r)
                if not test(r, x, y):
                    return False
                x = y
            return True
        return run

    def test(self, n: ast.Compare, op: ast.cmpop, other: ast.expr) -> Callable[[_Run, Any, Any], bool]:
        if isinstance(op, ast.Is | ast.IsNot):
            if not (isinstance(other, ast.Constant) and other.value is None):
                raise self.no(n, "is and is not are only for None. Use == here")
            blank = isinstance(op, ast.Is)
            return lambda r, x, y: (x is None) == blank
        if isinstance(op, ast.Eq):
            return lambda r, x, y: _equal(x, y)
        if isinstance(op, ast.NotEq):
            return lambda r, x, y: not _equal(x, y)
        if isinstance(op, ast.In):
            return _in
        if isinstance(op, ast.NotIn):
            return lambda r, x, y: not _in(r, x, y)
        how = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}[type(op)]

        def ordered(r: _Run, x: Any, y: Any) -> bool:
            _order(x, y)
            return how(x, y)
        return ordered

    def value_IfExp(self, n: ast.IfExp) -> Work:
        test, yes, no = self.value(n.test), self.value(n.body), self.value(n.orelse)
        return lambda r: yes(r) if test(r) else no(r)

    def value_List(self, n: ast.List | ast.Tuple) -> Work:
        parts = [self.value(e) for e in n.elts]
        return lambda r: _list([p(r) for p in parts])

    value_Tuple = value_List

    def value_Dict(self, n: ast.Dict) -> Work:
        if None in n.keys:
            raise self.no(n, "** cannot be used here")
        pairs = [(self.value(k), self.value(v)) for k, v in zip(n.keys, n.values) if k]
        return lambda r: {_key(k(r)): v(r) for k, v in pairs}

    def value_ListComp(self, n: ast.ListComp | ast.GeneratorExp) -> Work:
        if len(n.generators) != 1 or n.generators[0].is_async:
            raise self.no(n, "Use one for in it")
        g = n.generators[0]
        over, before = self.value(g.iter), set(self.names)
        put = self.target(g.target)
        tests, each, w = [self.value(t) for t in g.ifs], self.value(n.elt), _weight(n.elt, g.target, *g.ifs)
        mine = self.names - before
        self.names = before

        def run(r: _Run) -> list:
            out: list = []
            kept = dict(r.names)
            for v in _each(r, over(r)):
                r.spend(w)
                put(r, v)
                if all(t(r) for t in tests):
                    out.append(each(r))
            r.names = {k: v for k, v in r.names.items() if k not in mine} | kept  # its names are its own
            return _list(out, r.longest)
        return run

    value_GeneratorExp = value_ListComp

    def value_Subscript(self, n: ast.Subscript) -> Work:
        holder = self.value(n.value)
        if isinstance(n.slice, ast.Slice):
            if n.slice.step:
                raise self.no(n, "Write a part as [from:to]")
            ends = [self.value(e) if e else None for e in (n.slice.lower, n.slice.upper)]

            def part(r: _Run) -> Any:
                v = holder(r)
                if not isinstance(v, str | list | tuple):
                    raise CodeError(f"{_a(v)} has no parts".capitalize())
                a, b = (None if e is None else _whole(e(r), "[from:to]") for e in ends)
                return r.weigh(v[a:b])
            return part
        index = self.value(n.slice)
        written = isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str)
        if isinstance(n.slice, ast.Constant) and isinstance(n.slice.value, str):
            self.words.add(n.slice.value)

        def item(r: _Run) -> Any:
            v, at = holder(r), index(r)
            if isinstance(v, Row | NewRow):
                if not written:
                    raise CodeError('Write the name of the column itself, as in row["Invoice number"]')
                return _cell(r, v, at)
            if isinstance(v, Record):
                return _property(r, v, _want(at, TEXT, "[...]"))
            if isinstance(v, dict):
                if _key(at) not in v:
                    if r.whole:  # what a table holds is not for everyone who reads why it could not be made
                        raise CodeError("There is no such value in it. Use .get(...) for one that can be missing")
                    raise CodeError(f"There is no {_say(at)!r} in it. Use .get(...) for one that can be missing")
                return v[at]
            if not isinstance(v, str | list | tuple):
                raise CodeError(f"{_a(v)} has no parts".capitalize())
            return v[_place(v, at)]
        return item

    def value_Attribute(self, n: ast.Attribute) -> Work:
        of, name = self.value(n.value), n.attr
        if self.on_tables:
            self.words.add(name)
            if name not in OF_A_DATE:
                self.columns.append((name, n.lineno))

            def of_row(r: _Run) -> Any:
                v = of(r)
                if isinstance(v, Row | NewRow):
                    return _cell(r, v, name)
                if name not in OF_A_DATE:
                    raise CodeError(f"{_a(v)} has no .{name}".capitalize())
                return Decimal(getattr(_want(v, DATE, "." + name), name))
            return of_row
        if self.on_records:
            if name not in OF_A_DATE:
                self.types.append(("", (name,), n.lineno))
            def part_of(r: _Run) -> Any:
                v = of(r)
                if isinstance(v, Record):
                    return _property(r, v, name)
                if name not in OF_A_DATE:
                    raise CodeError(f"{_a(v)} has no .{name}".capitalize())
                return Decimal(getattr(_want(v, DATE, "." + name), name))
            return part_of
        if name not in OF_A_DATE:
            raise self.no(n, f".{name} has to be followed by brackets" if name in METHODS else f".{name} cannot be used in a function")
        return lambda r: Decimal(getattr(_want(of(r), DATE, "." + name), name))

    def value_Call(self, n: ast.Call) -> Work:
        word = n.func.id if isinstance(n.func, ast.Name) else n.func.attr if isinstance(n.func, ast.Attribute) else ""
        if word == "sorted" and isinstance(n.func, ast.Name) and n.keywords:
            return self.sorted_by(n)
        if self.on_records and word == "ask_system" and isinstance(n.func, ast.Name):
            return self.outside(n)
        if self.on_records and word == "ask_model" and isinstance(n.func, ast.Name):
            return self.of_a_model(n)
        if self.on_records and (word in ON_RECORDS if isinstance(n.func, ast.Name) else word == "linked"):
            return self.on_a_record(n, word)
        if self.on_tables and word in MAKES_A_ROW and isinstance(n.func, ast.Name):
            return self.a_row(n, word)
        if self.on_tables and word == "key" and isinstance(n.func, ast.Name) and not n.keywords:
            self.counted(n, word, 1, 1)
            return _as_key(self.value(n.args[0]))
        if n.keywords or any(isinstance(a, ast.Starred) for a in n.args):
            raise self.no(n, "Give the values one after the other, without names or a star")
        args = [self.value(a) for a in n.args]
        if isinstance(n.func, ast.Attribute):
            if n.func.attr not in METHODS:
                raise self.no(n, f".{n.func.attr}() cannot be used in a function. You can use {', '.join(METHODS)}")
            of, name = self.value(n.func.value), n.func.attr
            kind, work, least, most = METHODS[name]
            self.counted(n, name, least, most)

            def method(r: _Run) -> Any:
                v = of(r)
                if not isinstance(v, kind):
                    raise CodeError(f"{_a(v)} has no .{name}()".capitalize())
                out = work(r, v, *(a(r) for a in args))
                return r.weigh(out) if name != "get" else out
            return method
        if not isinstance(n.func, ast.Name):
            raise self.no(n, f"This {_NOT_CALLED}")
        self.dated |= n.func.id == "today"
        if self.on_tables and n.func.id == "today":
            raise self.no(n, "today() would make old rows out of date. Use it in a formula of the object type instead")
        if (name := n.func.id) not in FUNCTIONS:  # ``read`` looks whether there is such a function
            self.calls.append((name, len(args), n.lineno))
            return lambda r: _other(r, name, [a(r) for a in args])
        do, least, most = FUNCTIONS[n.func.id]
        self.counted(n, n.func.id, least, most)
        return lambda r: do(r, *(a(r) for a in args))

    def sorted_by(self, n: ast.Call) -> Work:
        """``sorted(invoices, key=lambda i: i.due, reverse=True)``."""
        by, back = None, False
        for k in n.keywords:
            if k.arg == "key" and isinstance(k.value, ast.Lambda) and [a.arg for a in ast.walk(k.value.args) if isinstance(a, ast.arg)] == [
                    a.arg for a in k.value.args.args] and len(k.value.args.args) == 1 and not k.value.args.defaults:
                by = k.value
            elif k.arg == "reverse" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, bool):
                back = k.value.value
            else:
                raise self.no(n, "Write it as sorted(rows, key=lambda x: ..., reverse=True). Both can be left out")
        self.counted(n, "sorted", 1, 1)
        over, before = self.value(n.args[0]), set(self.names)
        name = self.new_name(by, by.args.args[0].arg) if by else ""
        each, w = self.value(by.body) if by else None, _weight(by) if by else 1
        self.names = before

        def run(r: _Run) -> list:
            kept = dict(r.names)

            def key(v: Any) -> Any:
                r.spend(w)
                if each is None:
                    return v
                r.names[name] = v
                return each(r)
            try:
                values = over(r)
                if each is None and isinstance(values, list | tuple) and values and isinstance(values[0], list | tuple):
                    rows = _sorted(r, values)
                    return rows[::-1] if back else rows
                return _sorted_by(r, values, key, back)
            finally:
                r.names = kept
        return run

    def on_a_record(self, n: ast.Call, word: str) -> Work:
        """What only a function that works on records can call."""
        if any(isinstance(a, ast.Starred) for a in n.args) or any(k.arg is None for k in n.keywords):
            raise self.no(n, "A star cannot be used here")
        if n.keywords and word not in ("find", "create", "change"):
            raise self.no(n, f"{word} takes no values with a name")
        if word in CHANGING and not self.changes:
            raise self.no(n, f"Only a function that gives changes can {word}. Write -> changes")
        self.counted(n, word, *(ON_RECORDS[word] if word in ON_RECORDS else (1, 1)))
        args = list(n.args)
        fixed = ""  # the type or link that is meant, which is written and not worked out, so that it can be checked on saving
        if word in ("find", "create", "linked"):
            fixed = self.said_name(args.pop(0))
        if word in ("link", "unlink") and len(args) == 3:
            fixed = self.said_name(args.pop())
        if word in ("linked", "link", "unlink"):
            self.links.add(fixed)
        more = args.pop() if word in ("find", "create", "change") and len(args) == (2 if word == "change" else 1) else None
        if more is not None and not isinstance(more, ast.Dict):
            raise self.no(n, f'Name the properties, as in {word}(..., amount=5) or {word}(..., {{"amount": 5}})')
        if word in ("find", "create", "change"):
            keys = [k.value for k in more.keys if isinstance(k, ast.Constant)] if isinstance(more, ast.Dict) else []
            self.types.append((fixed, (*(str(k) for k in keys), *(str(k.arg) for k in n.keywords)), n.lineno))
        parts, table = [self.value(a) for a in args], self.value(more) if more else None
        named = [(str(k.arg), self.value(k.value)) for k in n.keywords]
        holder = self.value(n.func.value) if isinstance(n.func, ast.Attribute) else None

        def run(r: _Run) -> Any:
            if r.world is None:
                raise CodeError("This function works on records, so it cannot be run here")
            r.spend(10)
            given = [_a_record(p(r), word) for p in ([holder] if holder else parts)]
            if holder:
                out: Any = r.world.linked(given[0], fixed)
            elif word in ("link", "unlink"):
                out = getattr(r.world, word)(*given, fixed or None)
            elif word == "delete":
                out = None
                r.world.delete(given[0])
            else:
                values = {_want(k, TEXT, "The name of a property"): v for k, v in (table(r) if table else {}).items()}
                for k, p in named:
                    if k in values:
                        raise CodeError(f"{k} is given twice")
                    values[k] = p(r)
                out = getattr(r.world, word)(given[0] if word == "change" else fixed, values)
            if isinstance(out, list):
                r.spend(len(out))
            return out
        return run

    def a_row(self, n: ast.Call, word: str) -> Work:
        """``new_row(invoice, payment, paid=5, {"Paid on": payment.day})``: the rows it is made from, then its columns."""
        args = list(n.args)
        more = args.pop() if args and isinstance(args[-1], ast.Dict) else None
        if not args or any(isinstance(a, ast.Starred | ast.Dict) for a in args) or any(k.arg is None for k in n.keywords):
            raise self.no(n, f"Name the rows it is made from first, and then its columns, as in {word}(invoice, paid=5)")
        keys = [k.value for k in more.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)] if isinstance(more, ast.Dict) else []
        if isinstance(more, ast.Dict) and len(keys) < len(more.keys):
            raise self.no(n, 'Write the names of the columns themselves, as in {"Paid on": payment.day}')
        names = [*(str(k) for k in keys), *(str(k.arg) for k in n.keywords)]
        if len(set(names)) < len(names):
            raise self.no(n, "A column is given twice")
        if word == "new_row" and not names:
            raise self.no(n, "The row has no columns. Give it some, as in new_row(invoice, paid=5)")
        self.writes |= dict.fromkeys(names)
        self.copies |= word == "copy_row"
        rows = [self.value(a) for a in args]
        values = [self.value(v) for v in [*(more.values if isinstance(more, ast.Dict) else []), *(k.value for k in n.keywords)]]

        def run(r: _Run) -> NewRow:
            made_from: list[Row] = []
            for i, work in enumerate(rows):
                v = work(r)
                if word == "copy_row" and i == 0 and not isinstance(v, Row):
                    raise CodeError(f"copy_row needs the row to copy first, and got {_a(v)}")
                made_from += v if isinstance(v, list) else [v]
                r.spend(len(v) if isinstance(v, list) else 1)
            if (wrong := next((x for x in made_from if not isinstance(x, Row)), None)) is not None or None in made_from:
                raise CodeError("A row is made from rows of the tables" + (", and not from one that was just made" if isinstance(wrong, NewRow) else f", and got {_a(wrong)}"))
            if not made_from:
                raise CodeError("It says no row that this one is made from")
            r.spend(5)
            return NewRow({name: _cell_value(name, v(r)) for name, v in zip(names, values)}, tuple(made_from), word == "copy_row")
        return run

    def outside(self, n: ast.Call) -> Work:
        """``ask_system("rates", currency="USD")``. What is asked has to be written there, so that it can be checked on saving."""
        if len(n.args) != 1 or not isinstance(n.args[0], ast.Constant) or not isinstance(n.args[0].value, str) or any(k.arg is None for k in n.keywords):
            raise self.no(n, 'Write it as ask_system("rates", currency="USD"), with the name of the system in quotes')
        name, given = n.args[0].value, [(str(k.arg), self.value(k.value)) for k in n.keywords]
        self.asks.append((name, frozenset(k for k, _ in given), n.lineno))

        def run(r: _Run) -> Any:
            if r.world is None:
                raise CodeError("This function asks another system, so it cannot be run here")
            r.spend(100)
            out = r.world.ask_system(name, {k: v(r) for k, v in given})
            r.spend(_size(out))
            return out
        return run

    def of_a_model(self, n: ast.Call) -> Work:
        """``ask_model("What is wanted?", gives=["refund", "repair"], message=note.text)``. The question and the form of the answer are
        written there, so that nothing in the data can change them. So are the records that the model may look up by itself, as in
        ``reads={"Invoice": ["number", "amount"]}``, the functions that it may call, as in ``calls=[late_fee]``,
        and those whose changes it may ask for, as in ``does=[remind]``."""
        given = {k.arg: k.value for k in n.keywords}
        question = n.args[0].value if len(n.args) == 1 and isinstance(n.args[0], ast.Constant) else None
        if not isinstance(question, str) or not question.strip() or None in given or "gives" not in given or len(given) < 2:
            raise self.no(n, 'Write it as ask_model("What is wanted?", gives=["refund", "repair"], message=note.text), with the question in quotes')
        if (shape := _shape(given.pop("gives"))) is None:
            raise self.no(n, 'gives has to be "number", "text", "date", "yesno", a list of up to 30 words such as ["refund", "repair"], '
                             'or a table of these such as {"kind": ["refund", "repair"], "amount": "number"}')
        reads: dict[str, tuple[str, ...]] = {}
        if "reads" in given:
            if (found := _readable(given.pop("reads"))) is None:
                raise self.no(n, f'reads names up to {MAX_READABLE} types with up to {MAX_INPUTS} of their properties, as in {{"Invoice": ["number", "amount"]}}')
            reads = found
            self.types += [(name, properties, n.lineno) for name, properties in reads.items()]
        calls = self.functions_named(n, "calls", "late_fee", given)
        does = self.functions_named(n, "does", "remind", given)
        if does and not self.changes:
            raise self.no(n, "Only a function that gives changes can let the model change something. Write -> changes")
        if both := set(calls) & set(does):
            raise self.no(n, f"{min(both)} is in calls and in does. One that gives changes belongs in does")
        self.calls += [*((name, None, n.lineno) for name in calls), *((name, DOES, n.lineno) for name in does)]
        self.shows += [(name, frozenset(t.casefold() for t in reads)) for name in does]
        if not given and not reads:
            raise self.no(n, "Hand the model a value, as in message=note.text, or let it look up records with reads")
        if len(given) > MAX_INPUTS:
            raise self.no(n, f"The model can be handed {MAX_INPUTS} values")
        values = [(str(k), self.value(v)) for k, v in given.items()]
        self.model = True

        def run(r: _Run) -> Any:
            if r.world is None:
                raise CodeError("This function asks a model, so it cannot be run here")
            r.spend(100)
            some, more = ({name: Usable(r.others[name], partial(_other, r, name)) for name in names} for names in (calls, does))
            return r.world.ask_model(question, shape, {k: v(r) for k, v in values}, reads, some, more)
        return run

    def functions_named(self, n: ast.Call, word: str, such_as: str, given: dict[str | None, ast.expr]) -> list[str]:
        """The functions that a model may use, taken out of ``given``."""
        if word not in given:
            return []
        some = given.pop(word)
        names = [e.id for e in some.elts if isinstance(e, ast.Name) and e.id not in KNOWN and e.id != LOOK_UP] if isinstance(some, ast.List) else []
        if not isinstance(some, ast.List) or not 1 <= len(names) <= MAX_CALLABLE or not len(names) == len(some.elts) == len(set(names)):
            raise self.no(n, f"{word} names up to {MAX_CALLABLE} functions of this workspace, as in {word}=[{such_as}]")
        return names

    def said_name(self, n: ast.expr) -> str:
        """The name of a type or a link, written as it is or as a text."""
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value:
            return n.value
        if isinstance(n, ast.Name) and n.id not in self.names:
            return n.id
        raise self.no(n, _NAME_IT)

    def counted(self, n: ast.Call, name: str, least: int, most: int) -> None:
        if not least <= len(n.args) <= most:
            raise self.no(n, f"{name} takes {least if least == most else f'{least} to {most}'} value{'' if least == most == 1 else 's'}, not {len(n.args)}")

    def value_JoinedStr(self, n: ast.JoinedStr) -> Work:
        parts: list[Work] = []
        for p in n.values:
            if isinstance(p, ast.Constant):
                parts.append(_always(str(p.value)))
                continue
            if not isinstance(p, ast.FormattedValue) or p.conversion != -1:
                raise self.no(n, "This cannot be used in a text")
            spec = "".join(str(s.value) for s in p.format_spec.values if isinstance(s, ast.Constant)) if isinstance(p.format_spec, ast.JoinedStr) else ""
            if p.format_spec and spec not in _SPECS:
                raise self.no(n, "Write a number in a text as {x}, {x:.2f} or {x:,.2f}, with 0 to 4 decimals")
            parts.append(_formatted(self.value(p.value), spec))
        return lambda r: r.weigh(_text("".join(p(r) for p in parts)))


_NAME_IT = 'Write the name of the type or link itself, as in Invoice or "Sales invoice"'
_NOT_SET = "A record is changed with change(record, amount=5), and not by giving its property a value"
_ROW_NOT_SET = "A row stays as it is. Make a new one, as in copy_row(row, paid=5)"
_NOT_CALLED = f"cannot be called in a function. You can use {', '.join(FUNCTIONS)}, and the functions in code by their name"
_SPECS = {f"{comma}.{n}f" for comma in ("", ",") for n in range(5)}


def _always(v: Any) -> Work:
    return lambda r: v


def _formatted(work: Work, spec: str) -> Work:
    if not spec:
        return lambda r: _say(work(r))
    places = Decimal(1).scaleb(-int(spec[-2]))
    return lambda r: format(_want(work(r), NUMBER, "{...:" + spec + "}").quantize(places, ROUND_HALF_UP) + 0, spec)


def _read(r: _Run, name: str) -> Any:
    try:
        return r.names[name]
    except KeyError:
        raise CodeError(f"{name} has no value here") from None


def _a_record(v: Any, word: str) -> Record:
    if not isinstance(v, Record):
        raise CodeError(f"{word} needs a record, and got {_a(v)}")
    return v


def _as_key(work: Work) -> Work:
    """A text as a join compares it: capitals and spaces do not matter. The rest is compared as it is."""
    from .profiling import normalize_key

    def run(r: _Run) -> Any:
        v = work(r)
        return normalize_key(v) if isinstance(v, str) else v
    return run


def _cell(r: _Run, v: Row | NewRow, name: str) -> Any:
    if isinstance(v, NewRow):
        raise CodeError("A row that was just made cannot be read. Keep the value under a name of its own")
    r.spend(8)
    out = v.table.read(v, name)
    return _number(out) if isinstance(out, Decimal) else out


def _cell_value(name: str, v: Any) -> Any:
    if v is not None and _kind(v) not in (NUMBER, TEXT, DATE, YESNO):
        raise CodeError(f"{name} gets {_a(v)}, and a column holds a number, a text, a date or yes and no")
    return v


def _property(r: _Run, v: Record, name: str) -> Any:
    if r.world is None:
        raise CodeError("This function works on records, so it cannot be run here")
    r.spend(2)
    out = r.world.read(v, name)
    return _number(out) if isinstance(out, Decimal) else out


def _shape(n: ast.expr, inside: bool = False) -> Any:
    """The form of an answer: the name of a kind, a tuple of words, or a table of these. None when it is none."""
    if isinstance(n, ast.Constant):
        return n.value if n.value in KINDS else None
    if isinstance(n, ast.List):
        words = tuple(e.value for e in n.elts if isinstance(e, ast.Constant) and isinstance(e.value, str) and 0 < len(e.value.strip()) <= 100)
        return words if 2 <= len(words) <= 30 and len(words) == len(n.elts) == len(set(words)) else None
    if isinstance(n, ast.Dict) and not inside and 1 <= len(n.keys) <= 10:
        out = {k.value: _shape(v, True) for k, v in zip(n.keys, n.values) if isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value.isidentifier()}
        return out if len(out) == len(n.keys) and all(v is not None for v in out.values()) else None
    return None


def _readable(n: ast.expr) -> dict[str, tuple[str, ...]] | None:
    """The types that a model may look up, each with the properties that it sees. None when it is not written like that."""
    if not isinstance(n, ast.Dict) or not 1 <= len(n.keys) <= MAX_READABLE:
        return None
    out: dict[str, tuple[str, ...]] = {}
    for k, v in zip(n.keys, n.values):
        words = [e.value for e in v.elts if isinstance(e, ast.Constant) and isinstance(e.value, str) and e.value] if isinstance(v, ast.List) else []
        if not (isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value and isinstance(v, ast.List) and 1 <= len(words) <= MAX_INPUTS and len(words) == len(v.elts) == len(set(words))):
            return None
        out[k.value] = tuple(words)
    return out if len({name.casefold() for name in out}) == len(n.keys) else None


def _size(v: Any) -> int:
    return 1 + sum(map(_size, v.values() if isinstance(v, dict) else v if isinstance(v, list) else ()))


def _each(run: _Run, v: Any) -> Any:
    if isinstance(v, str | list | tuple | dict):
        if run.whole:
            run.spend(len(v) >> 4)
        return list(v)  # as it is now, so that a loop over a list that it adds to ends
    raise CodeError(f"{_a(v)} cannot be gone through one by one".capitalize())


def _place(v: Any, at: Any) -> int:
    n = _whole(at, "[...]")
    if not -len(v) <= n < len(v):
        raise CodeError(f"There is no place {n}: it has {len(v)}")
    return n


def _word(n: ast.AST) -> str:
    said = {"Import": "import", "ImportFrom": "import", "Lambda": "lambda", "With": "with", "Try": "try", "Raise": "raise", "FunctionDef": "A function inside a function",
            "ClassDef": "class", "Global": "global", "Nonlocal": "nonlocal", "Delete": "del", "Await": "await", "Yield": "yield", "YieldFrom": "yield",
            "Assert": "assert", "Match": "match", "NamedExpr": ":=", "Set": "A set", "SetComp": "A set", "DictComp": "A table made with for", "Starred": "*"}
    return said.get(type(n).__name__, type(n).__name__)


def _said_kind(n: ast.expr | None) -> tuple[str, bool] | None:
    """``number`` or ``number | None``."""
    blank = False
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) and isinstance(n.right, ast.Constant) and n.right.value is None:
        n, blank = n.left, True
    return (KINDS[n.id], blank) if isinstance(n, ast.Name) and n.id in KINDS else None


def _said_list(n: ast.expr | None) -> tuple[str, bool] | None:
    """``list[number]`` or ``list[number | None]``."""
    return _said_kind(n.slice) if _is_list(n) else None


def _is_list(n: ast.expr | None) -> TypeGuard[ast.Subscript]:
    return isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == "list"


def _is_rows(n: ast.expr | None) -> bool:
    return isinstance(n, ast.Name) and n.id == ROWS


def _said_record(n: ast.expr | None) -> tuple[str, bool] | None:
    """``Invoice``, ``"Sales invoice"``, or one of them with ``| None``."""
    blank = False
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.BitOr) and isinstance(n.right, ast.Constant) and n.right.value is None:
        n, blank = n.left, True
    if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value:
        return n.value, blank
    return (n.id, blank) if isinstance(n, ast.Name) and n.id[:1].isupper() else None


def _lets_it_change(n: ast.AST) -> bool:
    """Whether this asks a model that may ask for changes."""
    return isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "ask_model" and any(k.arg == "does" for k in n.keywords)


def _searches(f: ast.FunctionDef) -> bool:
    """Whether it looks for records, or asks another system or a model. ``find(x)`` with a value of its own calls a function named find, saved before the word
    meant a search."""
    own = {a.arg for a in f.args.args} | {n.id for n in ast.walk(f) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    return any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in ("ask_system", "ask_model") and (
        n.keywords or bool(n.args) and isinstance(n.args[0], ast.Constant)) for n in ast.walk(f)) or any(
        isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "find" and (
        not n.args or (isinstance(n.args[0], ast.Constant) and isinstance(n.args[0].value, str)) or (isinstance(n.args[0], ast.Name) and n.args[0].id not in own)) for n in ast.walk(f))


def read(text: str, others: Mapping[str, Function] | None = None) -> Function:
    """The function that ``text`` holds, or a ``CodeError`` that says what is wrong and where. It can call ``others``."""
    f, others = parsed(text), others or {}
    for name, count, line in f.calls:
        if name == f.name:
            raise CodeError("A function cannot call itself", line)
        if (o := others.get(name)) is None:
            raise CodeError(_NAME_IT if name == "find" else f"{name} {_NOT_CALLED}", line)
        if count == DOES:
            _can_be_asked_for(f, o, line)
        elif o.on_records:
            raise CodeError(f"{name} works on records or asks something elsewhere, so no other function can call it", line)
        if count not in (None, DOES) and count != len(o.inputs):
            raise CodeError(f"{o.use} takes {len(o.inputs)} value{'' if len(o.inputs) == 1 else 's'}, not {count}", line)
        if f.name in behind(o, others):
            raise CodeError(f"{name} calls {f.name}, so the two would go on calling each other", line)
        if (far := _far(o, others)) >= FAR:
            raise CodeError(f"With {name} it is {far + 1} functions deep, and {FAR} is the most", line)
    return f


def _can_be_asked_for(f: Function, o: Function, line: int) -> None:
    """Refuse one that a model cannot run to change something."""
    if o.gives != CHANGES:
        raise CodeError(f"{o.use} gives a {o.gives} and changes nothing. In does belong functions that give changes", line)
    if o.elsewhere:
        raise CodeError(f"{o.name} asks {o.elsewhere} itself, so a model cannot ask for its changes", line)
    needs = {kind for _, kind, blank in o.inputs if kind.endswith(RECORD) and not blank}
    for types in [types for name, types in f.shows if name == o.name]:
        if gone := sorted(k.removesuffix(RECORD) for k in needs if k.removesuffix(RECORD).casefold() not in types):
            raise CodeError(f"{o.use} needs a record of {gone[0]}, which the model has to find first. Name {gone[0]} in reads", line)


def behind(f: Function, others: Mapping[str, Function]) -> set[str]:
    """Every function that ``f`` calls, also through another."""
    found, new = set[str](), {f.name}
    while new := {name for n in new for name, _, _ in (f if n == f.name else others[n]).calls if name in others} - found:
        found |= new
    return found


def _far(f: Function, others: Mapping[str, Function], known: dict[str, int] | None = None) -> int:
    """How many functions deep it goes, itself included."""
    known = {} if known is None else known
    if f.name not in known:
        known[f.name] = 1 + max((_far(others[n], others, known) for n, _, _ in f.calls if n in others), default=0)
    return known[f.name]


@lru_cache(maxsize=256)
def parsed(text: str) -> Function:
    """The same without a look at the functions that it calls."""
    if len(text) > MAX_TABLE_CODE:
        raise CodeError(f"A function can have {MAX_CODE:,} characters")
    try:
        nodes = ast.parse(text).body
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise CodeError(f"This is not Python: {getattr(exc, 'msg', None) or 'it cannot be read'}", getattr(exc, "lineno", None)) from exc
    if len(nodes) != 1 or not isinstance(nodes[0], ast.FunctionDef):
        raise CodeError("Write one function, and nothing before or after it, as in: def fee(amount: number) -> number:")
    f = nodes[0]
    changes = isinstance(f.returns, ast.Name) and f.returns.id == CHANGES
    on_tables = _is_rows(f.returns) or any(_is_rows(a.annotation) for a in f.args.args)
    if len(text) > MAX_CODE and not on_tables:
        raise CodeError(f"A function can have {MAX_CODE:,} characters")
    if on_tables and not (_is_rows(f.returns) and all(_is_rows(a.annotation) for a in f.args.args)):
        raise CodeError("One that works on whole tables takes rows and gives rows, as in def settle(invoices: rows, payments: rows) -> rows:", f.lineno)
    record = _said_record(f.returns.slice if _is_list(f.returns) else f.returns)
    reader = _Reader(text, changes or record is not None or any(_said_record(a.annotation) for a in f.args.args)
                     or not on_tables and _searches(f), changes, on_tables)
    if f.decorator_list or f.args.vararg or f.args.kwarg or f.args.kwonlyargs or f.args.posonlyargs or f.args.defaults or getattr(f, "type_params", None):
        raise CodeError("A function here has plain inputs: no star, no value to start with and nothing above it", f.lineno)
    if f.name.startswith("_") or f.name in KNOWN or (reader.on_records and f.name in ON_RECORDS) or f.name != f.name.lower() or not f.name.isascii():
        raise CodeError(f"{f.name} cannot be the name. Use small letters, and not the name of something that is there already", f.lineno)
    if len(f.name) > MAX_NAME:
        raise CodeError(f"The name can have {MAX_NAME} letters", f.lineno)
    if not 1 <= len(f.args.args) <= MAX_INPUTS:
        raise CodeError(f"A function has 1 to {MAX_INPUTS} inputs", f.lineno)
    inputs, gaps = [], set()
    for a in f.args.args:
        if on_tables:
            inputs.append((reader.new_name(a, a.arg), ROWS, False))
            continue
        many = _said_list(a.annotation)
        if one := _said_record(a.annotation):
            inputs.append((reader.new_name(a, a.arg), record_of(one[0]), one[1]))
            reader.types.append((one[0], (), a.lineno))
            continue
        if (kind := many or _said_kind(a.annotation)) is None:
            raise CodeError(f"Say what {a.arg} is: number, text, date or yesno, as in {a.arg}: number, or {a.arg}: list[number]. "
                            f"For a record name its type, as in {a.arg}: Invoice. Add | None if it can be blank", a.lineno)
        inputs.append((reader.new_name(a, a.arg), list_of(kind[0]) if many else kind[0], not many and kind[1]))
        if many and kind[1]:
            gaps.add(a.arg)
    gives_many = (record_of(record[0]), record[1]) if record and _is_list(f.returns) else _said_list(f.returns)
    if (gives := (CHANGES, False) if changes else (ROWS, False) if on_tables else gives_many or (record_of(record[0]), record[1]) if record else gives_many or _said_kind(f.returns)) is None:
        raise CodeError("Say what it gives: -> number, -> text, -> date, -> yesno, a list such as -> list[number], records such as -> list[Invoice], or -> changes", f.lineno)
    if record:
        reader.types.append((record[0], (), f.lineno))
    if changes and not any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and (n.func.id in CHANGING or _lets_it_change(n)) for n in ast.walk(f)):
        raise CodeError("It never changes anything. Use change, create, link, unlink or delete", f.lineno)
    if not changes and not any(isinstance(n, ast.Return) and n.value for n in ast.walk(f)):
        raise CodeError("It never gives a value. Use return", f.lineno)
    try:
        body = reader.block(f.body)
    except RecursionError as exc:
        raise CodeError("There are too many parts inside each other") from exc

    def work(r: _Run) -> Any:
        out = body(r)
        return out[0] if out is not None else None
    return Function(f.name, " ".join((ast.get_docstring(f) or "").split())[:300], tuple(inputs), list_of(gives[0]) if gives_many else gives[0], work, frozenset(gaps),
                    bool(gives_many and gives[1]), tuple(reader.calls), reader.dated, reader.on_records, tuple(reader.types), frozenset(reader.links),
                    on_tables, tuple(reader.columns), frozenset(reader.words), tuple(reader.writes), tuple(reader.asks), reader.model, reader.copies, tuple(reader.shows))
