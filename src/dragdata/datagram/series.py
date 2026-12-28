"""Values over time: what the readings of a pump, or the prices of a product, say one after the other.

Nothing is stored. A formula such as ``series(Reading, taken_at, pressure)`` reads the linked records each time, so a value
over time is never out of date and leads to the rows behind it. ``latest`` and ``earliest`` give the one value at an end of
it, for other formulas, metrics and rules.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, time
from decimal import Decimal, localcontext
from typing import Any

KIND = "line of values over time"  # as a formula says what it got
TYPE = "time series"
TIMED = ("latest", "earliest", "series")
MAX_POINTS, STRETCHES = 1000, 400  # more points than the first are drawn as averages of the second many stretches

Point = tuple[datetime | None, Any]  # when, and the value


def moment(v: Any) -> datetime | None:
    """A stored date or time, or a date that a formula worked out. Times with a zone are told in UTC, as the others have none."""
    if isinstance(v, date) and not isinstance(v, datetime):
        return datetime.combine(v, time())
    try:
        at = v if isinstance(v, datetime) else datetime.fromisoformat(str(v))
    except ValueError:
        return None
    try:
        return at.astimezone(UTC).replace(tzinfo=None) if at.tzinfo else at
    except OverflowError:  # the first or the last day there is, which is another one in UTC
        return None


def at_end(how: str, points: Iterable[Point]) -> Any:
    """The value at the latest or the earliest time. Not known if a record has no time, as it could be the one, or if two
    records at that time say different things."""
    found = list(points)
    times = [at for at, _ in found if at is not None]
    if not found or len(times) < len(found):
        return None
    end = max(times) if how == "latest" else min(times)
    said = [v for at, v in found if at == end]
    return said[0] if all(v == said[0] for v in said) else None


def line(points: Iterable[Point]) -> dict | None:
    """The points in order, and how many records had no time or no value. A long line is drawn from averages, each with the
    lowest and the highest value of its stretch, so that a short peak still shows."""
    found = list(points)
    usable: list[tuple[datetime, Decimal]] = sorted((at, v) for at, v in found if at is not None and v is not None)
    if not usable:
        return None
    out: dict[str, Any] = {"count": len(usable), "left_out": len(found) - len(usable), "averages": len(usable) > MAX_POINTS,
                           "latest": _plain(usable[-1][1])}
    if len(usable) <= MAX_POINTS:
        return {**out, "points": [{"at": _say(at), "value": _plain(v)} for at, v in usable]}
    start, width = usable[0][0], (usable[-1][0] - usable[0][0]) / STRETCHES
    parts: dict[int, list[tuple[datetime, Decimal]]] = {}
    for at, v in usable:
        parts.setdefault(min(STRETCHES - 1, int((at - start) / width)) if width else 0, []).append((at, v))
    return {**out, "points": [{"at": _say(p[0][0]), "value": _plain(_average([v for _, v in p])),
                               "low": _plain(min(v for _, v in p)), "high": _plain(max(v for _, v in p))} for p in parts.values()]}


def _average(values: list[Decimal]) -> Decimal:
    """Rounded to ten places. Numbers of any length keep their digits, as the usual 28 can be too few for them."""
    longest = max(v.adjusted() for v in values) - min(int(v.as_tuple().exponent) for v in values)
    with localcontext(prec=max(28, longest + 40)):
        return round(sum(values, Decimal(0)) / len(values), 10)


def _say(at: datetime) -> str:
    return at.date().isoformat() if at.time() == time() else at.isoformat()


def _plain(v: Decimal) -> Any:
    from .actions import _plain as plain  # it builds on this module
    return plain(v)
