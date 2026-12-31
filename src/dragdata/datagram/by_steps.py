"""Functions that an owner puts together from steps, without writing code.

The steps are chosen in a form: look for records, go through them, add up, calculate, decide, ask a model or another system,
change something. They are turned into the small part of Python that ``small_python`` runs, and that text is what is saved,
checked, kept by version and called. So a function made of steps can do nothing that one in code cannot, and everything that
works for one works for the other. The steps are kept beside the text, so that the form can be opened again.

What a step says stands in the text as a value that is written out, never as a piece of code: a name is a name that this module
has checked, and anything else is quoted.
"""
from __future__ import annotations

import keyword
import re
from collections.abc import Iterable
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal, Union

from pydantic import Field, field_validator, model_validator

from . import small_python as P
from .actions import Scalar, _Strict

MAX_STEPS, DEEP, MAX_PARTS = 40, 3, 10
ROW = "row"  # what a record is called in the text while a list is gone through
_NAME = re.compile(r"[a-z][a-z0-9_]{0,39}\Z", re.ASCII)
_GAP = re.compile(r"\{([^{}]*)\}")
_FORM = Literal["number", "text", "date", "yesno"]
Word = Annotated[str, Field(min_length=1, max_length=200)]


def _name(v: str) -> str:
    if not _NAME.match(v) or keyword.iskeyword(v) or v == ROW or v in P.KNOWN or v in P.ON_RECORDS:
        raise ValueError(f"{v or 'Nothing'} cannot be a name here. Use small letters, digits and _, and not a word that means something already")
    return v


def _word(v: str) -> str:
    """The name of a part of a question or an answer, which can be ``date`` or ``text`` too."""
    if not v.isidentifier() or keyword.iskeyword(v) or not v.isascii() or v.startswith("_"):
        raise ValueError(f"{v or 'Nothing'} cannot be a name here. Use letters, digits and _")
    return v


Name = Annotated[str, Field(max_length=40)]


class _Named(_Strict):
    name: Name

    @field_validator("name")
    @classmethod
    def _checked(cls, v: str) -> str:
        return _name(v)


class Value(_Strict):
    """One value: what ``of`` names, or ``part`` of it (a property of a record, or a part of an answer), or one that is written
    down, or the day of today. In the conditions of a list, ``part`` alone is about the record that is looked at."""
    of: str | None = Field(default=None, max_length=40)
    part: Word | None = None
    fixed: Scalar | None = None
    is_date: bool = False  # ``fixed`` is a day, written as 2026-12-31
    today: bool = False
    if_blank: Scalar | None = None  # what stands for it when there is none

    @model_validator(mode="after")
    def _one(self) -> Value:
        if (self.of is not None or self.part is not None) + (self.fixed is not None) + self.today != 1:
            raise ValueError("Choose one value: something from before, one that you write, or today")
        if self.is_date:
            try:
                date.fromisoformat(str(self.fixed))
            except ValueError as exc:
                raise ValueError(f"{self.fixed} is not a day. Write it as 2026-12-31") from exc
        return self


class Condition(_Strict):
    left: Value
    op: Literal["is", "is_not", "less", "at_most", "more", "at_least", "contains", "blank", "not_blank"]
    right: Value | None = None

    @model_validator(mode="after")
    def _both(self) -> Condition:
        if (self.right is None) != (self.op in ("blank", "not_blank")):
            raise ValueError("Say what to compare it with" if self.right is None else "There is nothing to compare it with")
        return self


class Conditions(_Strict):
    """All of them have to hold, or one of them."""
    match: Literal["all", "any"] = "all"
    tests: list[Condition] = Field(min_length=1, max_length=MAX_PARTS)


class Set(_Strict):
    property: Word
    value: Value


class Records(_Named):
    """A list of records: those of a type, those linked to a record, or some of an earlier list."""
    do: Literal["records"]
    type: Word | None = None
    equal: list[Set] = Field(default_factory=list, max_length=MAX_PARTS)  # with ``type``: what the search looks for
    linked_to: str | None = None
    link: Word | None = None  # with ``linked_to``: the type or the name of the link
    among: str | None = None
    only: Conditions | None = None
    by: Word | None = None  # the property that says which comes first
    largest_first: bool = False
    first: int | None = Field(default=None, ge=1, le=P.MAX_LIST)
    one: bool = False  # the first of them alone, or a blank

    @model_validator(mode="after")
    def _from(self) -> Records:
        if sum(v is not None for v in (self.type, self.linked_to, self.among)) != 1 or (self.link is None) != (self.linked_to is None):
            raise ValueError(f"Say where the records of {self.name} come from")
        if self.equal and self.type is None:
            raise ValueError("Only a search in all records of a type can look for values. Use a condition here")
        return self


class Total(_Named):
    do: Literal["total"]
    how: Literal["count", "sum", "average", "smallest", "largest", "values"]
    of: str
    part: Word | None = None  # the property, for a list of records


class Sum(_Strict):
    op: Literal["+", "-", "*", "/"]
    value: Value


class Calculate(_Named):
    """One after the other, as on a pocket calculator."""
    do: Literal["calculate"]
    start: Value
    then: list[Sum] = Field(default_factory=list, max_length=MAX_PARTS)
    decimals: int | None = Field(default=None, ge=0, le=10)


class Text(_Named):
    """A text with gaps, as in ``{customer.city}``."""
    do: Literal["text"]
    text: str = Field(min_length=1, max_length=2_000)


class Case(_Strict):
    when: Conditions
    value: Value


class Choose(_Named):
    """The value of the first case that holds."""
    do: Literal["choose"]
    cases: list[Case] = Field(min_length=1, max_length=MAX_PARTS)
    otherwise: Value | None = None


class Handed(_Strict):
    """A value that the model or the other system gets, under a name of its own."""
    name: Name
    value: Value

    @field_validator("name")
    @classmethod
    def _checked(cls, v: str) -> str:
        return _word(v)


Words = Annotated[list[Annotated[str, Field(min_length=1, max_length=100)]], Field(min_length=2, max_length=30)]


class Readable(_Strict):
    """A type whose records the model may look up by itself, and the properties that it sees of them."""
    type: Word
    properties: list[Word] = Field(min_length=1, max_length=P.MAX_INPUTS)


class AskModel(_Named):
    do: Literal["ask_model"]
    question: str = Field(min_length=1, max_length=1_000)
    gives: _FORM | Words | dict[str, _FORM | Words]
    hand: list[Handed] = Field(default_factory=list, max_length=P.MAX_INPUTS)
    reads: list[Readable] = Field(default_factory=list, max_length=P.MAX_READABLE)
    calls: list[Annotated[str, Field(max_length=P.MAX_NAME, pattern=r"^[a-z][a-z0-9_]*$")]] = Field(default_factory=list, max_length=P.MAX_CALLABLE)
    does: list[Annotated[str, Field(max_length=P.MAX_NAME, pattern=r"^[a-z][a-z0-9_]*$")]] = Field(default_factory=list, max_length=P.MAX_CALLABLE)  # it may ask for their changes

    @model_validator(mode="after")
    def _something(self) -> AskModel:
        if not self.hand and not self.reads:
            raise ValueError(f"Hand the model a value for {self.name}, or let it look up records")
        return self

    @field_validator("gives")
    @classmethod
    def _parts(cls, v: Any) -> Any:
        for k in v if isinstance(v, dict) else ():
            _word(k)
        return v


class AskSystem(_Named):
    do: Literal["ask_system"]
    system: Word
    hand: list[Handed] = Field(default_factory=list, max_length=20)


class Call(_Named):
    """Another function of the workspace, with its inputs in their order."""
    do: Literal["call"]
    function: Annotated[str, Field(max_length=P.MAX_NAME, pattern=r"^[a-z][a-z0-9_]*$")]
    values: list[Value] = Field(min_length=1, max_length=P.MAX_INPUTS)


class Create(_Named):
    do: Literal["create"]
    type: Word
    set: list[Set] = Field(default_factory=list, max_length=30)


class Change(_Strict):
    do: Literal["change"]
    of: str
    set: list[Set] = Field(min_length=1, max_length=30)


class Link(_Strict):
    do: Literal["link", "unlink"]
    of: str
    to: str
    link: Word | None = None


class Delete(_Strict):
    do: Literal["delete"]
    of: str


class ForEach(_Named):
    """Its steps for every record of a list, which is called ``name`` in them."""
    do: Literal["for_each"]
    of: str
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)


class When(_Strict):
    do: Literal["when"]
    when: Conditions
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    otherwise: list[Step] = Field(default_factory=list, max_length=MAX_STEPS)


Step = Annotated[Union[Records, Total, Calculate, Text, Choose, AskModel, AskSystem, Call, Create, Change, Link, Delete, ForEach, When], Field(discriminator="do")]


class Input(_Named):
    kind: _FORM | None = None
    type: Word | None = None  # a record of this type, and not a value
    many: bool = False  # a list of values
    blank: bool = False

    @model_validator(mode="after")
    def _said(self) -> Input:
        if (self.kind is None) == (self.type is None):
            raise ValueError(f"Say what {self.name} is")
        if self.type and self.many:
            raise ValueError(f"{self.name} can be one record. Look for the others in a step")
        return self


class Gives(_Strict):
    """What comes out. Without a kind and a type, it is what the function changes."""
    kind: _FORM | None = None
    type: Word | None = None
    many: bool = False
    value: Value | None = None

    @model_validator(mode="after")
    def _said(self) -> Gives:
        if self.kind and self.type or (self.value is None) != (self.kind is None and self.type is None):
            raise ValueError("Say what it gives, and which value that is")
        return self


class Steps(_Strict):
    name: Annotated[str, Field(min_length=1, max_length=P.MAX_NAME)]
    about: str = Field(default="", max_length=300)
    inputs: list[Input] = Field(min_length=1, max_length=P.MAX_INPUTS)
    steps: list[Step] = Field(default_factory=list, max_length=MAX_STEPS)
    gives: Gives

    @field_validator("name")
    @classmethod
    def _checked(cls, v: str) -> str:
        if not v.isidentifier() or keyword.iskeyword(v) or not v.isascii() or v != v.lower():  # the rest is said when the text is read
            raise ValueError(f"{v} cannot be the name. Use small letters, digits and _")
        return v

    def code(self) -> str:
        return _Writer().function(self)

    def step_at(self, line: int | None) -> str | None:
        """Which step the line of the text belongs to, as ``2`` or ``3.1``."""
        w = _Writer()
        w.function(self)
        return w.at.get(line or 0)


ForEach.model_rebuild()
When.model_rebuild()
Steps.model_rebuild()

_SIGN = {"is": "==", "is_not": "!=", "less": "<", "at_most": "<=", "more": ">", "at_least": ">="}


def _fixed(v: Any, day: bool = False) -> str:
    if isinstance(v, str):
        return f"date({v!r})" if day else repr(v)
    return format(Decimal(str(v)), "f") if not isinstance(v, bool) else repr(v)


def _kind(kind: str | None, type_name: str | None, many: bool, blank: bool) -> str:
    one = (repr(type_name) if type_name else str(kind)) + (" | None" if blank else "")
    return f"list[{one}]" if many else one


class _Writer:
    """Writes the text, with one line for each thing that is worked out, and notes which step each line belongs to."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.at: dict[int, str] = {}
        self.known: set[str] = set()
        self.answers: set[str] = set()  # the names of tables that a model or another system gave. The other names with parts are records
        self.step = ""
        self.count = 0

    def function(self, s: Steps) -> str:
        for i in s.inputs:
            self._new(i.name)
        gives = P.CHANGES if s.gives.value is None else _kind(s.gives.kind, s.gives.type, s.gives.many, bool(s.gives.type or s.gives.many) and not (s.gives.type and s.gives.many))
        self.lines.append(f"def {s.name}({', '.join(f'{i.name}: {_kind(i.kind, i.type, i.many, i.blank)}' for i in s.inputs)}) -> {gives}:")
        if s.about.strip():
            self._line(1, repr(" ".join(s.about.split())))
        self._block(s.steps, 1, "")
        self.step = "the answer"
        if s.gives.value is not None:
            self._line(1, f"return {self._value(s.gives.value)}")
        return "\n".join(self.lines) + "\n"

    # ----------------------------------------------------------------- names
    def _wrong(self, why: str) -> ValueError:
        return ValueError(f"Step {self.step}: {why}" if self.step[:1].isdigit() else f"{self.step.capitalize()}: {why}" if self.step else why)

    def _new(self, name: str, answer: bool = False) -> str:
        if name in self.known:
            raise self._wrong(f"there is already something called {name}")
        self.known.add(name)
        (self.answers.add if answer else self.answers.discard)(name)
        return name

    def _have(self, name: str) -> str:
        if name not in self.known:
            raise self._wrong(f"nothing before it is called {name or 'that'}")
        return name

    # ----------------------------------------------------------------- lines
    def _line(self, deep: int, text: str) -> None:
        self.lines.append("    " * deep + text)
        if self.step:
            self.at[len(self.lines)] = self.step

    def _block(self, steps: Iterable[Any], deep: int, before: str) -> None:
        if deep > DEEP + 1:
            raise self._wrong(f"steps can be {DEEP} deep inside each other")
        for n, s in enumerate(steps, 1):
            self.step = f"{before}{n}"
            self.count += 1
            if self.count > MAX_STEPS:
                raise self._wrong(f"a function can have {MAX_STEPS} steps")
            here = self.step
            getattr(self, f"_do_{'link' if s.do == 'unlink' else s.do}")(s, deep)
            self.step = here

    def _inside(self, steps: list[Any], deep: int, before: str) -> None:
        """What gets a name inside is not known after it: a loop may never run, and a condition may not hold."""
        known = set(self.known)
        self._block(steps, deep, before)
        self.known = known

    # ----------------------------------------------------------------- values
    def _part(self, part: str, of_an_answer: bool) -> str:
        """A property is written as ``.due`` where that can be done, because its name is then looked up when the function is saved."""
        plain = part.isidentifier() and part.isascii() and not keyword.iskeyword(part) and part not in P.OF_A_DATE
        return f".{part}" if plain and not of_an_answer else f"[{part!r}]"

    def _value(self, v: Value, row: bool = False, answers: bool = False) -> str:
        if v.today:
            out = "today()"
        elif v.fixed is not None:
            out = _fixed(v.fixed, v.is_date)
        else:
            if v.of is None and not row:
                raise self._wrong("say whose value it is")
            out = ROW if v.of is None else self._have(v.of)
            out += self._part(v.part, answers if v.of is None else v.of in self.answers) if v.part else ""
        return out if v.if_blank is None else f"({out} if {out} is not None else {_fixed(v.if_blank)})"

    def _tests(self, c: Conditions, row: bool = False, answers: bool = False) -> str:
        out = []
        for t in c.tests:
            left = self._value(t.left, row, answers)
            if t.right is None:
                out.append(f"{left} is {'not ' if t.op == 'not_blank' else ''}None")
                continue
            right = self._value(t.right, row, answers)
            if t.op in ("is", "is_not"):
                out.append(f"{left} {_SIGN[t.op]} {right}")
                continue
            there = [f"{text} is not None" for text, v in ((left, t.left), (right, t.right)) if v.fixed is None and not v.today and v.if_blank is None]
            out.append(" and ".join([*there, f"{right} in {left}" if t.op == "contains" else f"{left} {_SIGN[t.op]} {right}"]))  # a blank meets none of these
        return out[0] if len(out) == 1 else (" and " if c.match == "all" else " or ").join(f"({x})" for x in out)

    def _table(self, of: list[Set]) -> str:
        names = [s.property for s in of]
        if twice := next((n for n in names if names.count(n) > 1), None):
            raise self._wrong(f"{twice} is given twice")
        return "{" + ", ".join(f"{s.property!r}: {self._value(s.value)}" for s in of) + "}"

    # ----------------------------------------------------------------- steps
    def _do_records(self, s: Records, deep: int) -> None:
        if s.type is not None:
            out = f"find({s.type!r}, {self._table(s.equal)})" if s.equal else f"find({s.type!r})"
        else:
            out = f"{self._have(s.linked_to)}.linked({s.link!r})" if s.linked_to is not None else self._have(s.among or "")
        answers = s.among in self.answers
        if s.only:
            out = f"[{ROW} for {ROW} in {out} if {self._tests(s.only, True, answers)}]"
        if s.by:
            out = f"sorted({out}, key=lambda {ROW}: {ROW}{self._part(s.by, answers)}, reverse={s.largest_first})"
        name = self._new(s.name, answers)
        self._line(deep, f"{name} = {out}")
        if s.one:
            self._line(deep, f"{name} = {name}[0] if {name} else None")
        elif s.first:
            self._line(deep, f"{name} = {name}[:{s.first}]")

    def _do_total(self, s: Total, deep: int) -> None:
        of = self._have(s.of)
        values = f"[{ROW}{self._part(s.part, of in self.answers)} for {ROW} in {of}]" if s.part else of
        out = {"count": f"len({of})", "sum": f"sum({values})", "values": values, "average": f"sum({values}) / len({of}) if {of} else None",
               "smallest": f"min({values}) if {of} else None", "largest": f"max({values}) if {of} else None"}[s.how]
        self._line(deep, f"{self._new(s.name)} = {out}")

    def _again(self, name: str) -> str:
        """A name for a value that can also be one from before, which then gets a new value, such as what is left to hand out."""
        self.known.add(name)
        self.answers.discard(name)
        return name

    def _do_calculate(self, s: Calculate, deep: int) -> None:
        out = self._value(s.start)
        for n, x in enumerate(s.then):
            out = f"{f'({out})' if n else out} {x.op} {self._value(x.value)}"
        self._line(deep, f"{self._again(s.name)} = {out if s.decimals is None else f'round({out}, {s.decimals})'}")

    def _do_text(self, s: Text, deep: int) -> None:
        parts, at = [], 0
        for gap in _GAP.finditer(s.text):
            of, _, part = gap[1].partition(".")
            if before := s.text[at:gap.start()]:
                parts.append(repr(before))
            parts.append(f"str({self._have(of.strip())}{self._part(part.strip(), of.strip() in self.answers) if part.strip() else ''})")
            at = gap.end()
        if rest := s.text[at:]:
            parts.append(repr(rest))
        self._line(deep, f"{self._again(s.name)} = {' + '.join(parts)}")

    def _do_choose(self, s: Choose, deep: int) -> None:
        out = "".join(f"{self._value(c.value)} if {self._tests(c.when)} else " for c in s.cases)
        self._line(deep, f"{self._again(s.name)} = {out}{self._value(s.otherwise) if s.otherwise else None}")

    def _handed(self, of: list[Handed]) -> str:
        if len({h.name for h in of}) < len(of):
            raise self._wrong("two values have the same name")
        return "".join(f", {h.name}={self._value(h.value)}" for h in of)

    def _do_ask_model(self, s: AskModel, deep: int) -> None:
        if some := {"gives", "reads", "calls", "does"} & {h.name for h in s.hand}:
            raise self._wrong(f"{min(some)} cannot be the name of a value")
        reads = {r.type: r.properties for r in s.reads}
        if len({name.casefold() for name in reads}) < len(s.reads):
            raise self._wrong("a type is chosen twice")
        calls = "".join(f", {word}=[{', '.join(names)}]" for word, names in (("calls", s.calls), ("does", s.does)) if names)
        self._line(deep, f"{self._new(s.name, True)} = ask_model({s.question!r}, gives={s.gives!r}{f', reads={reads!r}' if reads else ''}{calls}{self._handed(s.hand)})")

    def _do_ask_system(self, s: AskSystem, deep: int) -> None:
        self._line(deep, f"{self._new(s.name, True)} = ask_system({s.system!r}{self._handed(s.hand)})")

    def _do_call(self, s: Call, deep: int) -> None:
        self._line(deep, f"{self._new(s.name)} = {s.function}({', '.join(self._value(v) for v in s.values)})")

    def _do_create(self, s: Create, deep: int) -> None:
        values = self._table(s.set)
        self._line(deep, f"{self._new(s.name)} = create({s.type!r}{', ' + values if s.set else ''})")

    def _do_change(self, s: Change, deep: int) -> None:
        self._line(deep, f"change({self._have(s.of)}, {self._table(s.set)})")

    def _do_link(self, s: Link, deep: int) -> None:
        self._line(deep, f"{s.do}({self._have(s.of)}, {self._have(s.to)}{f', {s.link!r}' if s.link else ''})")

    def _do_delete(self, s: Delete, deep: int) -> None:
        self._line(deep, f"delete({self._have(s.of)})")

    def _do_for_each(self, s: ForEach, deep: int) -> None:
        here, known = self.step, set(self.known)
        self._line(deep, f"for {s.name} in {self._have(s.of)}:")
        self._new(s.name, s.of in self.answers)
        self._inside(s.steps, deep + 1, f"{here}.")
        self.known = known

    def _do_when(self, s: When, deep: int) -> None:
        here = self.step
        self._line(deep, f"if {self._tests(s.when)}:")
        self._inside(s.steps, deep + 1, f"{here}.")
        if s.otherwise:
            self._line(deep, "else:")
            self._inside(s.otherwise, deep + 1, f"{here}.else.")
