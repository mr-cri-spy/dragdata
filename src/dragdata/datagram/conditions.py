"""Comparing values, and the conditions of an action: its checks, which inputs it asks for, and which records can be chosen.

A condition is data: what is read, how it is compared, and with what. Nothing here is ever evaluated as code. The second
half answers which properties a stored definition reads, in one place, for everything that has to know: renames, hidden
properties, and what a property is used for.
"""
from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from decimal import Context, Decimal, InvalidOperation
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import areas, shapes

Name = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,59}$")]
PropName = Annotated[str, Field(min_length=1, max_length=120)]
Scalar = str | bool | int | float
WIDE = Context(prec=100)  # digits enough for every number that ``number`` takes; the usual 28 are not
SAID = {"eq": "is", "ne": "is not", "gt": "is more than", "gte": "is at least", "lt": "is less than", "lte": "is at most",
        "in": "is one of", "not_in": "is none of", "is_set": "has a value", "is_empty": "is empty",
        "near": "is within", "inside": "is inside", "touches": "touches", "like": "looks like", "not_like": "does not look like"}
TYPED = ("near", "inside", "touches", "like", "not_like")  # compared with something that a person writes, and nothing else


# --------------------------------------------------------------------------- values
def number(v: Any) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        n = Decimal(str(v).replace(",", "").strip())
    except InvalidOperation:
        return None
    return n if n.is_finite() and abs(n.adjusted()) < 30 else None


def plain(n: Decimal) -> int | float | str:
    """As JSON stores imported numbers; text only when a float would lose digits."""
    if n == n.to_integral_value():
        return int(n)
    return float(n) if Decimal(repr(float(n))) == n else format(n, "f")


def rounded(n: Decimal, to: str) -> Decimal:
    return n.quantize(Decimal(to), context=WIDE)


_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


def compare(left: Any, op: str, right: Any) -> bool:
    """Compare as numbers when both sides are numbers, else as text (ISO dates sort correctly)."""
    if op in ("is_set", "is_empty"):
        return (left not in (None, "", [])) == (op == "is_set")
    if op in ("in", "not_in"):
        return any(compare(left, "eq", x) for x in right) == (op == "in")
    if isinstance(right, list):  # another property, which holds several values
        return any(compare(left, "eq", x) for x in right) == (op == "eq") if op in ("eq", "ne") else any(compare(left, op, x) for x in right)
    if isinstance(left, dict):  # one of a list of groups: the condition is about any of its fields
        left = [*left.values()]
    if isinstance(left, list):  # true for a list when it is for one of its values, and "is not" when none of them is it
        return all(compare(x, op, right) for x in left) if op in ("ne", "not_like") else any(compare(x, op, right) for x in left)
    if op in ("like", "not_like"):
        return shapes.like(left, right) == (op == "like")
    if op in areas.OPS:
        return areas.holds(left, op, right)
    if left in (None, ""):
        return op == "ne"
    a, b = number(left), number(right)
    if a is None or b is None:
        if op in ("gt", "gte", "lt", "lte") and not (_ISO.match(str(left)) and _ISO.match(str(right))):
            return False  # "abc" > 5 has no answer, so the check does not pass
        a, b = str(left).casefold(), str(right).casefold()  # type: ignore[assignment]
    return {"eq": a == b, "ne": a != b, "gt": a > b, "gte": a >= b, "lt": a < b, "lte": a <= b}[op]


def typed(op: str, value: Any) -> None:
    """Refuse a comparison with something that could never be answered."""
    if op in ("like", "not_like"):
        shapes.check(value)
    areas.check(op, value)


# --------------------------------------------------------------------------- conditions
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Comparison(Strict):
    op: Literal["eq", "ne", "gt", "gte", "lt", "lte", "in", "not_in", "is_set", "is_empty", "near", "inside", "touches", "like", "not_like"]
    value: Scalar | list[Scalar] | None = None

    def _beside(self) -> bool:
        """Whether it is compared with something else than ``value``."""
        return False

    @model_validator(mode="after")
    def _right_side(self) -> Comparison:
        if self._beside():
            if self.value is not None or self.op in ("in", "not_in", "is_set", "is_empty", *TYPED):
                raise ValueError("a condition compares with one thing: a value, an input or a property")
            return self
        if self.op in ("in", "not_in") and not isinstance(self.value, list):
            raise ValueError(f"{self.op} needs a list of values")
        if self.op in ("eq", "ne", "gt", "gte", "lt", "lte") and (self.value is None or isinstance(self.value, list)):
            raise ValueError(f"{self.op} needs one value")
        typed(self.op, self.value)
        return self


class _Beside(Comparison):
    with_parameter: Name | None = None  # compare with an input instead of ``value``
    with_property: PropName | None = None  # or with a property of the action's object

    def _beside(self) -> bool:
        if self.with_parameter and self.with_property:
            raise ValueError("a condition compares with one thing: a value, an input or a property")
        return bool(self.with_parameter or self.with_property)

    def holds_for(self, left: Any, props: dict, given: dict) -> bool:
        """``props`` are those of the action's object. Next to a blank there is nothing to compare with, so it does not hold."""
        if not self._beside():
            return compare(left, self.op, self.value)
        right = given.get(self.with_parameter) if self.with_parameter else props.get(self.with_property or "")
        return right not in (None, "") and compare(left, self.op, right)


class Condition(_Beside):
    """Holds when ``<property, parameter, lookup or person> <op> <value>`` does."""
    property: PropName | None = None
    parameter: Name | None = None
    lookup: Name | None = None
    person: Literal["email", "role", "team"] | None = None  # of whoever asks for the action

    @model_validator(mode="after")
    def _one_subject(self) -> Condition:
        if sum(x is not None for x in (self.property, self.parameter, self.lookup, self.person)) != 1:
            raise ValueError("a check reads exactly one property, one parameter, one lookup, or who asks")
        if self.person == "team" and not (self.op in ("in", "not_in") and self.value and all(isinstance(v, str) for v in self.folders())):
            raise ValueError("a check on the team of who asks is \"in\" or \"not_in\" a list of folders, by their IDs")
        return self

    def folders(self) -> list[Any]:
        """The folders whose team it is about."""
        return self.value if self.person == "team" and isinstance(self.value, list) else []

    def holds(self, props: dict, given: dict, who: dict) -> bool:
        """``given`` holds the inputs and what the lookups found. ``who`` is empty for an agent or a rule, and then nothing
        about the person holds, "is not" neither: an unknown person is not known to be someone else. The same goes for a team
        that is no longer there."""
        if self.person == "team":
            there = [who.get("team", {}).get(f) for f in self.folders()]  # None for a folder that is gone
            return any(there) if self.op == "in" else all(x is False for x in there)
        if self.person:
            return bool(who.get(self.person)) and self.holds_for(who[self.person], props, given)
        return self.holds_for(props.get(self.property) if self.property else given.get(self.parameter or self.lookup or ""), props, given)


class Case(Condition):
    """Holds when its own condition and all of ``also`` do."""
    also: list[Condition] = Field(default_factory=list, max_length=5)


class Check(Case):
    """Passes when it holds, or one of ``either`` does; otherwise ``message`` is shown. Anything that "and" and "or" can say
    in brackets within brackets can be written like this, so there is no need for more depth."""
    message: str = Field(min_length=3, max_length=300)
    either: list[Case] = Field(default_factory=list, max_length=5)

    def passes(self, props: dict, given: dict, who: dict) -> bool:
        """Each value of a list has to pass the check as a whole: "Pune or Goa" lets a list with both through. So this looks
        for one value of each list with which no case holds. Such values break a condition of every case, and going case by
        case takes at most 6 to the power of 6 steps, however long the lists are and however many there are."""
        lists = {c.parameter: v or [None] for c in self.every() if c.parameter and isinstance(v := given.get(c.parameter), list)}
        cases: list[list[tuple[str, int]]] = []  # per case: a list, and which of its values break a condition (one bit each)
        for case in (self, *self.either):
            asks: list[tuple[str, int]] = []
            for c in (case, *case.also):
                if c.parameter in lists:
                    asks.append((c.parameter, sum(1 << i for i, v in enumerate(lists[c.parameter]) if not c.holds_for(v, props, given))))
                elif not c.holds(props, given, who):
                    break  # this case does not hold whatever the values are
            else:
                cases.append(asks)

        def fails(at: int, left: dict[str, int]) -> bool:
            """``left`` says which values of each list can still be the one."""
            return at == len(cases) or any(both and fails(at + 1, {**left, name: both})
                                           for name, bad in cases[at] if (both := left[name] & bad))

        return not fails(0, {name: (1 << len(vs)) - 1 for name, vs in lists.items()})

    def every(self) -> list[Condition]:
        """All of its conditions."""
        return [x for c in (self, *self.either) for x in (c, *c.also)]


class Fit(_Beside):
    """What a record must be like to be chosen for an input. ``property`` is one of that record."""
    property: PropName


class Start(Strict):
    """What an input holds when the form opens. The person can change it."""
    value: Scalar | None = None
    property: PropName | None = None  # of the object
    special: Literal["today", "submitted_by"] | None = None

    @model_validator(mode="after")
    def _one_source(self) -> Start:
        if sum(x is not None for x in (self.value, self.property, self.special)) != 1:
            raise ValueError("an input starts with exactly one of value, property or special")
        return self


# --------------------------------------------------------------------------- what a stored definition reads
def _parts(d: Mapping) -> Iterator[tuple[Mapping, str]]:
    """The conditions of an action definition, as stored, that are about its own object, and what each is for."""
    for c in d.get("checks") or ():
        for case in (c, *(c.get("either") or ())):
            for x in (case, *(case.get("also") or ())):
                yield x, "a check"
    for p in d.get("parameters") or ():
        for x in p.get("asked_if") or ():
            yield x, "decides what is asked"
        for x in p.get("only") or ():
            yield {"with_property": x.get("with_property")}, "limits what can be chosen"
        if p.get("start"):
            yield p["start"], "an input starts with it"


def reads(d: Mapping) -> list[tuple[str, str]]:
    """Every property of its own object that the checks and the form of ``d`` read, and what for."""
    return [(part[k], how) for part, how in _parts(d) for k in ("property", "with_property") if part.get(k)]


def teams(d: Mapping) -> set[str]:
    """The folders whose team decides something in ``d``."""
    return {f for c, _ in _parts(d) if c.get("person") == "team" for f in c.get("value") or ()}


def reads_chosen(d: Mapping) -> list[tuple[str, str]]:
    """The [type or interface, property] of the records that can be chosen, where it decides which ones."""
    return [(p["object_type_id"], x["property"]) for p in d.get("parameters") or () for x in p.get("only") or ()]


def varies(d: Mapping) -> bool:
    """Whether the form is not the same for every object."""
    return any(how in ("decides what is asked", "limits what can be chosen") and (c.get("property") or c.get("with_property"))
               for c, how in _parts(d))


def renamed(part: dict, names: Mapping[str, str]) -> dict:
    """A condition or a starting value under the new names of the properties of its own object."""
    out = {k: names.get(v, v) if k in ("property", "with_property") and v else v for k, v in part.items()}
    return {**out, **{k: [renamed(x, names) for x in out[k]] for k in ("either", "also") if out.get(k)}}


def renamed_input(p: dict, names: Mapping[str, str], chosen: Mapping[str, str] | None = None) -> dict:
    """The same for an input. ``chosen`` holds the new names on the records that can be chosen in it."""
    out = dict(p)
    if p.get("start"):
        out["start"] = renamed(p["start"], names)
    if p.get("asked_if"):
        out["asked_if"] = [renamed(x, names) for x in p["asked_if"]]
    if p.get("only"):
        out["only"] = [{**x, "property": (chosen or {}).get(x["property"], x["property"]),
                        **({"with_property": names.get(x["with_property"], x["with_property"])} if x.get("with_property") else {})}
                       for x in p["only"]]
    return out


def in_words(c: Mapping, labels: Mapping[str, str]) -> str:
    """A stored condition for an agent. ``labels`` holds what each input is called."""
    def call(name: str) -> str:
        return labels.get(name) or name.replace("_", " ")
    if c.get("person") == "team":  # which one is for people to know, and the message of a check says it
        return f"you are {'' if c['op'] == 'in' else 'not '}in the team that the owners chose"
    left = {"email": "your email address", "role": "your role"}[c["person"]] if c.get("person") else c.get("property") or call(
        c.get("parameter") or c.get("lookup") or "")
    right = call(c["with_parameter"]) if c.get("with_parameter") else c.get("with_property") or c.get("value")
    said = ", ".join(map(str, right)) if isinstance(right, list) else "" if right is None else str(right)
    return f"{left} {SAID[c['op']]} {said}".strip()
