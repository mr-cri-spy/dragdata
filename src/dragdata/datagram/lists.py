"""Properties that hold several values: the tags of an asset, the languages of a customer.

Its kind is ``list of`` another one. The values are kept as a JSON list, each once and in the order they were given, and a
property without values holds nothing, not an empty list. A condition is true for a list when it is true for one of its
values, and "is not" when it is true for none. Where only one value fits, as in a formula or a spreadsheet, a list is the
text of its values with ``; `` in between, or a JSON list if a value has such a sign itself. That text is read back as the
same list.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from decimal import Decimal
from typing import Any

from . import places

_OF = "list of "
_BETWEEN = ("\n", ";", "|", ",")  # the first of these that a text has is what stands between its values


def element(kind: str | None) -> str | None:
    """The kind of each value of a list, or None for a property that holds one value."""
    return kind[len(_OF):] if kind and kind.startswith(_OF) else None


def of(kind: str) -> str:
    """The kind of a property that holds several values of this kind."""
    return _OF + kind


def each(v: Any) -> list:
    """The values of a property, whether it holds one or a list."""
    return v if isinstance(v, list) else [v]


def flat(values: Iterable[Any]) -> Iterator[Any]:
    return (x for v in values for x in each(v))


def text(v: Any) -> Any:
    """A list as one text, which ``read`` takes apart into the same values. Anything else is given back as it is."""
    if not isinstance(v, list):
        return v
    said = [_say(x) for x in v]
    out = "; ".join(said)
    return out if [x.strip() if isinstance(x, str) else x for x in _split(out)] == said else json.dumps(v, ensure_ascii=False)  # one value is "Pune, India"


def _say(v: Any) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def read(v: Any, kind: str, chosen: bool = False) -> list | None:
    """What a cell or a person gives, as the values of a ``list of`` property. None if there are none. With ``chosen`` they
    are values already: "None" is then a word, not how a file says that there is nothing, and a number keeps all its digits."""
    from .profiling import normalize_value  # it builds on this module
    if isinstance(v, str):
        v = _split(v)
    found: dict[str, Any] = {}
    for x in each(v):
        if chosen and isinstance(x, str) and element(kind) == "text":
            x = " ".join(x.split())
        else:
            kept = normalize_value(_say(x) if isinstance(x, (list, dict)) else x, element(kind) or "text")
            x = _exact(x, kept) if chosen and isinstance(kept, float) else kept
        if x not in (None, ""):
            found.setdefault(str(x).casefold(), x if isinstance(x, (str, float)) or element(kind) == "decimal" else str(x))
    return [*found.values()] or None


def _exact(given: Any, kept: float) -> Any:
    """The number as it was given if a float has fewer digits, as with a property that holds one number."""
    from .conditions import number, plain  # not needed by the free check in the browser, which has no pydantic
    n = number(given) if isinstance(given, int) or isinstance(given, str) and "," not in given else None
    return kept if n is None or Decimal(repr(kept)) == n else plain(n)


def _split(s: str) -> list:
    if s.lstrip().startswith("["):  # as a system that knows lists writes them
        try:
            if isinstance(found := json.loads(s), list):
                return found
        except (ValueError, RecursionError):
            pass
    return s.split(next((b for b in _BETWEEN if b in s), "\n"))


def as_kept(v: Any, kind: str | None) -> Any:
    """A value for a property of this kind, as it is stored."""
    return read(v, kind, isinstance(v, list)) if kind and element(kind) else places.read(v) if kind == places.KIND else v
