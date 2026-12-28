"""How a metric is split: by a date per hour, day, week, month, quarter or year, and by a second property next to the first.

A period is named so that names in order are periods in order: 2026-04, 2026-W14, 2026 Q2. Where a year starts in another
month, as a financial year does, it is named after both years: 2026-27, and its first quarter 2026-27 Q1.

A number is split into bands instead, such as days overdue under 0, 0 to under 30, and 30 or more, or into steps of the
same width, such as 0 to under 50 and 50 to under 100.
"""
from __future__ import annotations

from bisect import bisect_right
from collections.abc import Collection, Sequence
from datetime import date
from decimal import ROUND_FLOOR, Context, Decimal, localcontext
from itertools import pairwise
from typing import Any, Literal

from .conditions import WIDE

Every = Literal["hour", "day", "week", "month", "quarter", "year"]
MAX_FILLED = 400  # periods between the first and the last. With more, one of the dates is surely a mistake
MAX_STEPS = 50  # of one width from the first to the last. With more, those with nothing in them are left out
MAX_BANDS = 12  # numbers at which one starts, so a chart of them can still be read


def period(value: Any, every: str, starts: int = 1) -> str | None:
    """The period that a stored date falls in, or None if it is no date. The day is the one that the file or person gave."""
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        return None
    if d.year < 2 or d.year > 9997:
        return None
    if every == "hour":
        said = str(value)[11:13]
        return f"{d.isoformat()} {said if said.isdigit() else '00'}:00"
    return _name(_index(d, every, starts), every, starts)


def _index(d: date, every: str, starts: int) -> int:
    if every in ("day", "week"):
        return d.toordinal() if every == "day" else (d.toordinal() - 1) // 7  # 1 January of year 1 was a Monday
    months = d.year * 12 + d.month - 1
    return months if every == "month" else (months - (starts - 1)) // (3 if every == "quarter" else 12)


def _name(i: int, every: str, starts: int) -> str:
    if every == "hour":
        return f"{date.fromordinal(i // 24).isoformat()} {i % 24:02}:00"
    if every == "day":
        return date.fromordinal(i).isoformat()
    if every == "week":
        y, w, _ = date.fromordinal(i * 7 + 1).isocalendar()
        return f"{y:04}-W{w:02}"
    if every == "month":
        return f"{i // 12:04}-{i % 12 + 1:02}"
    year = i // 4 if every == "quarter" else i
    said = f"{year:04}" if starts == 1 else f"{year:04}-{(year + 1) % 100:02}"
    return f"{said} Q{i % 4 + 1}" if every == "quarter" else said


def _back(name: str, every: str) -> int:
    """The number of a period from its name."""
    year = int(name[:4])
    if every == "hour":
        return date.fromisoformat(name[:10]).toordinal() * 24 + int(name[11:13])
    if every == "day":
        return date.fromisoformat(name).toordinal()
    if every == "week":
        return (date.fromisocalendar(year, int(name[6:]), 1).toordinal() - 1) // 7
    if every == "month":
        return year * 12 + int(name[5:]) - 1
    return year if every == "year" else year * 4 + int(name[-1]) - 1


def between(names: Collection[str], every: str, starts: int = 1) -> list[str]:
    """These periods and the ones in between, in order."""
    if not names:
        return []
    first, last = _back(min(names), every), _back(max(names), every)
    return sorted(names) if last - first >= MAX_FILLED else [_name(i, every, starts) for i in range(first, last + 1)]


NARROWEST = 1e-30  # below it the two ends of a step can have more digits than are worked out, and then look the same


def _starts(at: Sequence[int | float]) -> list[Decimal]:
    return [Decimal(str(x)) for x in at]


def _said(x: Decimal) -> str:
    """The number with every digit it has, and no zeros behind them."""
    return f"{x.normalize(Context(prec=len(x.as_tuple().digits))):,f}"


def bands(at: Sequence[int | float]) -> list[str]:
    """The names of the bands that start at these numbers, in order. The first one is everything below them."""
    said = [_said(x) for x in _starts(at)]
    return [f"under {said[0]}", *(f"{a} to under {b}" for a, b in pairwise(said)), f"{said[-1]} or more"]


def band(value: Decimal | None, at: Sequence[int | float]) -> str | None:
    """The band that a number falls in, or None if it is no number."""
    return None if value is None else bands(at)[bisect_right(_starts(at), value)]


def step(value: Decimal | None, width: int | float) -> str | None:
    """The step of this width that a number falls in, counted from 0, or None if it is no number."""
    if value is None:
        return None
    with localcontext(WIDE):  # the usual 28 digits are too few for a long number
        return _step(int((value / Decimal(str(width))).to_integral_value(ROUND_FLOOR)), width)


def _step(i: int, width: int | float) -> str:
    with localcontext(WIDE):
        a, b = (_said(n * Decimal(str(width))) for n in (i, i + 1))
    return f"{a} to under {b}"


def steps(names: Collection[str], width: int | float) -> list[str]:
    """These steps in order, with the empty ones in between unless there are too many for a chart."""
    with localcontext(WIDE):
        at = sorted(int((Decimal(n.split(" to under ")[0].replace(",", "")) / Decimal(str(width))).to_integral_value()) for n in names)
    return [_step(i, width) for i in (range(at[0], at[-1] + 1) if at and at[-1] - at[0] < MAX_STEPS else at)]
