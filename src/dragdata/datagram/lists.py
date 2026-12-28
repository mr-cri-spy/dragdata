"""Properties that hold several values: the tags of an asset, the languages of a customer.

Its kind is ``list of`` another one. The values are kept as a JSON list, each once and in the order they were given, and a
property without values holds nothing, not an empty list. A condition is true for a list when it is true for one of its
values, and "is not" when it is true for none. Where only one value fits, as in a formula or a spreadsheet, a list is the
text of its values with ``; `` in between, or a JSON list if a value has such a sign itself. That text is read back as the
same list.

Each value can also be a group of fields: the contacts of a customer, each with a name, a phone number and a role. The kind
then names the fields and what each holds, ``list of (name: text, since: date)``, so whoever has the kind can read a value. A
group is kept as an object with the fields that have a value, in the order of the kind. What cannot be read as one stays as it
was written, a text.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from decimal import Decimal
from typing import Any

from . import areas, places

_OF = "list of "
_BETWEEN = ("\n", ";", "|", ",")  # the first of these that a text has is what stands between its values
FIELD_KINDS = ("text", "integer", "decimal", "date", "datetime", "boolean", "email")
MAX_FIELDS = 20
_FIELD = rf"[A-Za-z][A-Za-z0-9_]{{0,79}}: (?:{'|'.join(FIELD_KINDS)})"
GROUPED = rf"^list of \({_FIELD}(?:, {_FIELD})*\)$"


def element(kind: str | None) -> str | None:
    """The kind of each value of a list, or None for a property that holds one value."""
    return kind[len(_OF):] if kind and kind.startswith(_OF) else None


def of(kind: str) -> str:
    """The kind of a property that holds several values of this kind."""
    return _OF + kind


def fields(kind: str | None) -> dict[str, str]:
    """What each field of a list of groups holds, or nothing for any other kind."""
    if not kind or not kind.startswith((_OF + "(", "(")):
        return {}
    return dict(f.split(": ", 1) for f in kind[kind.index("(") + 1:-1].split(", ") if ": " in f)


def problem(kind: str) -> str | None:
    """Why this cannot be the kind of a list of groups, if it is meant to be one."""
    if not kind.startswith(_OF + "("):
        return None
    if not re.fullmatch(GROUPED, kind):
        return f"Write a list of groups as list of (name: text, since: date). A field is one of {', '.join(FIELD_KINDS)}"
    names = [f.split(": ")[0].casefold() for f in kind[len(_OF) + 1:-1].split(", ")]
    if len(names) > MAX_FIELDS:
        return f"A group has at most {MAX_FIELDS} fields"
    return "A field is listed twice" if len(set(names)) < len(names) else None


def each(v: Any) -> list:
    """The values of a property, whether it holds one or a list."""
    return v if isinstance(v, list) else [v]


def flat(values: Iterable[Any]) -> Iterator[Any]:
    return (x for v in values for x in each(v))


def text(v: Any) -> Any:
    """A list as one text, which ``read`` takes apart into the same values. Anything else is given back as it is."""
    if not isinstance(v, list):
        return v
    if any(isinstance(x, dict) for x in v):
        return json.dumps(v, ensure_ascii=False)
    said = [_say(x) for x in v]
    out = "; ".join(said)
    return out if [x.strip() if isinstance(x, str) else x for x in _split(out)] == said else json.dumps(v, ensure_ascii=False)  # one value is "Pune, India"


def _say(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def read(v: Any, kind: str, chosen: bool = False) -> list | None:
    """What a cell or a person gives, as the values of a ``list of`` property. None if there are none. With ``chosen`` they
    are values already: "None" is then a word, not how a file says that there is nothing, and a number keeps all its digits."""
    one, held = element(kind) or "text", fields(kind)
    if isinstance(v, str):
        whole = one == "file" or one == places.KIND and places.point(v)
        if not whole and (given := _decoded(v, held or one == places.KIND)) is not None:
            v, chosen = given, True  # who writes JSON has a way to say that there is nothing
        else:
            v = [v] if whole else _split(v, held or one == places.KIND)
    found: dict[str, Any] = {}
    for x in each(v):
        x = _group(x, held, chosen) if held else _one(x, one, chosen)
        if x not in (None, ""):
            found.setdefault(str(x).casefold(), x if isinstance(x, (str, float, dict)) or one == "decimal" else str(x))
    return [*found.values()] or None


def _one(x: Any, kind: str, chosen: bool) -> Any:
    from .profiling import normalize_value  # it builds on this module
    if chosen and isinstance(x, str) and kind == "text":
        return " ".join(x.split())
    kept = normalize_value(_say(x) if isinstance(x, (list, dict)) else x, kind)
    return _exact(x, kept) if chosen and isinstance(kept, float) else kept


def _group(x: Any, held: dict[str, str], chosen: bool) -> Any:
    """One group: an object with the names of its fields, or a text with the values in their order, such as "Asha, 98200". One
    that says something for which there is no field stays as it is, so that nothing is lost without a word."""
    from .profiling import is_null  # as above
    if is_null(x):
        return None
    given = x
    if isinstance(given, str) and given.lstrip().startswith("{"):
        try:
            given, chosen = json.loads(given), True
        except (ValueError, RecursionError):
            pass
    if not isinstance(given, dict):
        cells = given if isinstance(given, list) else _say(given).split("|" if "|" in _say(given) else ",")
        given = dict(zip(held, cells, strict=False)) if len(cells) <= len(held) else None
    names = {n.casefold(): n for n in held}
    named: dict[str | None, Any] = {names.get(str(n).strip().casefold()): v for n, v in given.items()} if given is not None else {None: x}
    if None in named or given is not None and len(named) < len(given):
        return _say(x).strip()
    said = {n: _one(named[n], k, chosen) for n, k in held.items() if n in named}
    return {n: v for n, v in said.items() if v not in (None, "")} or None


def misfit(v: Any, kind: str | None) -> str | None:
    """What is wrong with a value that a person or an action gives for groups. A file's is kept as it is and noted there."""
    held = fields(kind)
    if not held or v is None:
        return None
    if any(not isinstance(x, dict) for x in each(v)):
        return f"holds groups with {', '.join(held)}, and what is given has something else"
    wrong = next(((n, k, x[n]) for x in each(v) for n, k in held.items() if n in x and not _fits(x[n], k)), None)
    return wrong and f"has a group in which {wrong[0]} is {str(wrong[2])[:60]!r}, and that is not of the kind {wrong[1]}"


def _fits(v: Any, kind: str) -> bool:
    """Whether a value that was read for a field is of its kind. One that could not be read is still the text that was given."""
    if kind == "boolean":
        return isinstance(v, bool)
    if kind == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if kind == "decimal":
        return isinstance(v, (int, float)) and not isinstance(v, bool) or isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v) is not None
    if kind == "email":
        return isinstance(v, str) and re.fullmatch(r"[^@\s]+@[^@\s]+", v) is not None
    if kind in ("date", "datetime"):
        try:
            datetime.fromisoformat(str(v))
        except ValueError:
            return False
    return True


def meets(v: Any, tests: Iterable[tuple[str, Callable[[Any], bool]]]) -> bool:
    """Whether one group of a list passes every test, each of one field."""
    tests = [*tests]
    return any(isinstance(x, dict) and all(test(x.get(name)) for name, test in tests) for x in each(v))


def _exact(given: Any, kept: float) -> Any:
    """The number as it was given if a float has fewer digits, as with a property that holds one number."""
    from .conditions import number, plain  # not needed by the free check in the browser, which has no pydantic
    n = number(given) if isinstance(given, int) or isinstance(given, str) and "," not in given else None
    return kept if n is None or Decimal(repr(kept)) == n else plain(n)


def _decoded(s: str, groups: Any = None) -> list | None:
    """The values of a text that is a JSON list, as a system that knows lists writes them, or one JSON object where groups are read."""
    if s.lstrip().startswith("[") or groups and s.lstrip().startswith("{"):
        try:
            found = json.loads(s)
            return found if isinstance(found, list) else [found]
        except (ValueError, RecursionError):
            pass
    return None


def _split(s: str, groups: Any = None) -> list:
    """With ``groups``, a comma or | is between the fields of one, and only a new line or ; between two of them. So it is with
    places, where a comma is between two numbers."""
    if (found := _decoded(s, groups)) is not None:
        return found
    return s.split(next((b for b in (_BETWEEN[:2] if groups else _BETWEEN) if b in s), "\n"))


def as_kept(v: Any, kind: str | None) -> Any:
    """A value for a property of this kind, as it is stored."""
    return read(v, kind, isinstance(v, list)) if kind and element(kind) else places.read(v) if kind == places.KIND else areas.read(v) if kind == areas.KIND else v
