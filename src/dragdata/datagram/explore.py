"""Explore: narrow down the objects of a type step by step, see how their values are spread, and go on to what they are linked to.

Nothing is stored. The objects are found by the same code as those of a metric, so an exploration that is saved as a
metric has the same objects. A reader gets no chart, column or condition on a property that is hidden from them.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import Any

from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import graphops as G
from . import interfaces as I
from . import linked as L
from . import measures as M
from .actions import WIDE, ActionError, PropName, _number, _plain, _rounded, _Strict
from .dashboards import _known, _order
from .visibility import View

MAX_STEPS, MAX_CHARTS, MAX_BARS, MAX_EXPORT = 4, 8, 12, 100_000
COUNT_LINKS_UP_TO = 5_000  # objects; beyond that it would take longer than the page itself
_DAY = re.compile(r"\d{4}-\d\d-\d\d")


class Step(_Strict):
    object_type_id: str = Field(max_length=40)
    link: str | None = Field(default=None, max_length=40)  # the link type that leads here from the step before
    conditions: list[M.Condition] = Field(default_factory=list, max_length=20)


class Exploration(_Strict):
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    columns: list[PropName] | None = Field(default=None, max_length=20)  # None: chosen here
    charts: list[PropName] | None = Field(default=None, max_length=MAX_CHARTS)  # None: chosen here
    sort: PropName | None = None
    descending: bool = False
    page: int = Field(default=0, ge=0, le=100_000)
    size: int = Field(default=25, ge=1, le=100)

    @model_validator(mode="after")
    def _shape(self) -> Exploration:
        if self.steps[0].link or any(s.link is None for s in self.steps[1:]):
            raise ValueError("every step after the first one needs the link that leads to it")
        return self


class _Given(M.Of):
    """Only the objects that the step before led to."""
    def __init__(self, found: set[str]):
        super().__init__("")
        object.__setattr__(self, "found", found)

    def ids(self, conn: Connection, ws: str, past: Any) -> set[str]:
        return self.found


def _about(conn: Connection, ws: str, s: Step, view: View) -> tuple[M.MeasureDefinition, I.Target]:
    d = M.MeasureDefinition(kind="metric", name="explored", title="Explored", object_type_id=s.object_type_id, conditions=s.conditions)
    return d, M._check_references(conn, ws, d, view)


def _find(conn: Connection, ws: str, x: Exploration, view: View, also: list[str] | None = None
          ) -> tuple[I.Target, list[tuple[Any, dict]], Counter, list[dict]]:
    """The objects of the last step with their values, those left out, and how many each step found."""
    types, links = G._type_map(conn, ws), list(G._link_type_map(conn, ws).values())
    given: _Given | None = None
    found: list[tuple[Any, dict]] = []
    trail: list[dict] = []
    for i, s in enumerate(x.steps):
        d, about = _about(conn, ws, s, view)
        if about.is_interface and len(x.steps) > 1:
            raise ActionError(f"{about.name} is an interface. Choose one object type to follow its links")
        if s.link:
            before = x.steps[i - 1].object_type_id
            end = next((e for e in L.ends(types, links, before) if e.link_type_id == s.link and e.type_id == about.id), None)
            if end is None:
                raise ActionError(f"There is no such link to {about.name}")
            given = _Given(M.Of._before(conn, ws, s.link, "target" if end.own == "source" else "source", {o.id for o, _ in found}, None))
        last = i == len(x.steps) - 1
        left_out: Counter = Counter()
        want = [p for p in also or [] if p in _known(about)] if last else []
        found = [*M._matching(conn, ws, d, about, left_out, also=want, of=given)]
        trail.append({"type": about.name, "total": len(found)})
    return about, found, left_out, trail


def _seen(about: I.Target, view: View) -> list[dict]:
    known = _known(about)
    return [p for p in about.properties if p["name"] in known and not about.hides(view, p["name"])]


def run(conn: Connection, ws: str, x: Exploration, view: View) -> dict:
    _, last = _about(conn, ws, x.steps[-1], view)
    seen = _seen(last, view)
    names = {p["name"] for p in seen}
    formulas = [n for n in (last.calculated.ready if last.calculated else {}) if n in names]
    asked = {*(x.columns or []), *(x.charts or []), *([x.sort] if x.sort else [])}
    also = [n for n in formulas if n in asked or None in (x.columns, x.charts)]
    about, found, left_out, trail = _find(conn, ws, x, view, also)
    kind = G._type_map(conn, ws).get(about.id) or {}
    own: set[str | None] = {kind.get("key_property"), kind.get("title_property")}
    charts = [c for n in x.charts if n in names and (c := _chart(n, found))] if x.charts is not None else _pick(seen, own, found)
    charts = [{**c, "warning": w} if c["kind"] == "number" and (w := _mixed(about, c["property"], found, view)) else c for c in charts]
    columns = [n for n in x.columns if n in names] if x.columns is not None else _columns(seen, own, found)
    page = _sorted(found, x, names)[x.page * x.size:(x.page + 1) * x.size]
    return {"type": {"id": about.id, "name": about.name}, "total": len(found), "left_out": dict(left_out), "steps": trail,
            "properties": [{"name": p["name"], "type": p.get("type"), "formula": p["name"] in formulas} for p in seen],
            "columns": columns, "columns_left_out": len(x.columns or []) - len([n for n in x.columns or [] if n in names]),
            "charts": charts, "links": [] if about.is_interface else _links(conn, ws, about.id, found),
            "objects": [{"id": o.id, "title": o.title, "type_id": o.object_type_id, "values": [v.get(c) for c in columns]} for o, v in page]}


def _sorted(found: list[tuple[Any, dict]], x: Exploration, names: set[str]) -> list[tuple[Any, dict]]:
    if not x.sort or x.sort not in names:
        return found
    keyed = [(_order(v.get(x.sort)), (o, v)) for o, v in found]
    full = sorted((k for k in keyed if k[0]), key=lambda k: k[0], reverse=x.descending)
    return [r for _, r in [*full, *(k for k in keyed if not k[0])]]  # those without a value come last either way


def export(conn: Connection, ws: str, x: Exploration, view: View) -> tuple[str, int]:
    """The objects as a CSV file, all of them and not only one page."""
    _, last = _about(conn, ws, x.steps[-1], view)
    names = [p["name"] for p in _seen(last, view)]
    columns = [c for c in (x.columns if x.columns is not None else names) if c in names]
    about, found, _, _ = _find(conn, ws, x, view, [*columns, *([x.sort] if x.sort and x.sort in names else [])])
    if len(found) > MAX_EXPORT:
        raise ActionError(f"These are more than {MAX_EXPORT:,} objects. Add a filter first")
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([_cell(c) for c in ("Name", *columns)])
    w.writerows([_cell(o.title), *(_cell(v.get(c)) for c in columns)] for o, v in _sorted(found, x, set(names)))
    return out.getvalue(), len(found)


def _cell(v: Any) -> Any:
    """A text that a spreadsheet would run as a formula is kept a text."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


# --------------------------------------------------------------------------- what is linked
def _links(conn: Connection, ws: str, type_id: str, found: list[tuple[Any, dict]]) -> list[dict]:
    """Where the links of these objects lead, with how many objects are there."""
    ids = {o.id for o, _ in found} if len(found) <= COUNT_LINKS_UP_TO else None
    return [{"link": e.link_type_id, "name": e.link, "type_id": e.type_id, "type": e.type_name,
             "count": None if ids is None else len(M.Of._before(conn, ws, e.link_type_id, "target" if e.own == "source" else "source", ids, None, known=True))}
            for e in L.ends(G._type_map(conn, ws), list(G._link_type_map(conn, ws).values()), type_id)]


# --------------------------------------------------------------------------- charts
def _has(v: Any) -> bool:
    return v not in (None, "")


def _kind(values: list[Any]) -> str:
    if values and all(isinstance(v, (int, float, Decimal)) and _number(v) is not None for v in values):  # else a filter takes them as text
        return "number"
    return "date" if values and all(isinstance(v, str) and _is_day(v) for v in values) else "text"


def _is_day(v: str) -> bool:
    if not _DAY.match(v):
        return False
    try:
        return bool(date.fromisoformat(v[:10]))
    except ValueError:
        return False


def _pick(seen: list[dict], own: set[str | None], found: list[tuple[Any, dict]]) -> list[dict]:
    """Charts of the properties that say something about the whole: not names or keys, where every object has its own."""
    out = []
    for p in seen:
        values = [v[p["name"]] for _, v in found if _has(v.get(p["name"]))]
        different = len({str(v).casefold() for v in values})
        if p["name"] in own or different < 2 or (_kind(values) == "text" and different > max(MAX_BARS, len(values) // 2)):
            continue
        if _kind(values) == "text" and different == len(values):
            continue
        out.append(_chart(p["name"], found))
    return [c for c in out if c][:6]


def _columns(seen: list[dict], own: set[str | None], found: list[tuple[Any, dict]]) -> list[str]:
    """Up to six properties that most of these objects have."""
    full = {p["name"]: n for p in seen if p["name"] not in own and (n := sum(_has(v.get(p["name"])) for _, v in found))}
    best = sorted(full, key=lambda n: -full[n])[:6]
    return [n for n in full if n in best]


def _chart(name: str, found: list[tuple[Any, dict]]) -> dict | None:
    values = [v[name] for _, v in found if _has(v.get(name))]
    if not values:
        return None
    kind = _kind(values)
    with localcontext(WIDE):
        bars, more = {"number": _numbers, "date": _dates, "text": _texts}[kind](values)
        out = {"property": name, "kind": kind, "bars": bars, "more": more, "without": len(found) - len(values)}
        if kind == "number":
            ns = [_number(v) or Decimal(0) for v in values]
            total = sum(ns, Decimal(0))
            out |= {"sum": _plain(total), "avg": _plain(_rounded(total / len(ns), "0.0001")), "min": _plain(min(ns)), "max": _plain(max(ns))}
    return out


def _texts(values: list[Any]) -> tuple[list[dict], int]:
    """The most common values. Two spellings that a filter takes as equal are one bar."""
    first: dict[Any, Any] = {}
    counts: Counter = Counter()
    for v in values:
        n = _number(v)
        k = str(v).casefold() if n is None else n
        first.setdefault(k, v)
        counts[k] += 1
    return [{"label": first[k], "count": c, "only": [{"op": "eq", "value": first[k]}]} for k, c in counts.most_common(MAX_BARS)], max(0, len(counts) - MAX_BARS)


def _numbers(values: list[Any]) -> tuple[list[dict], int]:
    """At most twelve ranges of the same round width."""
    ns = [_number(v) or Decimal(0) for v in values]
    low, high = min(ns), max(ns)
    if low == high:
        return [{"label": _plain(low), "count": len(ns), "only": [{"op": "eq", "value": _plain(low)}]}], 0
    size = Decimal(10) ** ((high - low) / 8).adjusted()
    step = next(s for m in (1, 2, 5, 10, 20) if high // (s := size * m) - low // s < MAX_BARS and (high - low) / s <= 9)
    # // cuts towards zero, which would put -5 and 5 in one range.
    def at(n: Decimal) -> int:
        return int((n / step).to_integral_value(rounding="ROUND_FLOOR"))
    counts = Counter(at(n) for n in ns)
    out = []
    for i in range(at(low), at(high) + 1):
        a, b = _plain(step * i), _plain(step * (i + 1))
        out.append({"label": a, "to": b, "count": counts[i], "only": [{"op": "gte", "value": a}, {"op": "lt", "value": b}]})
    return out, 0


def _dates(values: list[str]) -> tuple[list[dict], int]:
    """Days, months or years, whichever gives a readable number of bars, with the empty ones in between.

    Dates such as 9999-12-31 stand for "no end", so over a long span only years that occur are shown."""
    days = [date.fromisoformat(v[:10]) for v in values]
    low, high = min(days), max(days)
    months = (high.year - low.year) * 12 + high.month - low.month
    size = 10 if (high - low).days < MAX_BARS else 7 if months < 24 else 4  # how much of 2026-12-24 names the bar

    def start(d: date) -> date:
        return d if size == 10 else d.replace(day=1) if size == 7 else d.replace(month=1, day=1)

    def after(d: date) -> date | None:
        try:
            return d + timedelta(days=1) if size == 10 else start(d + timedelta(days=32)) if size == 7 else d.replace(year=d.year + 1)
        except (OverflowError, ValueError):
            return None  # nothing comes after the year 9999
    counts = Counter(start(d) for d in days)
    if size == 4 and high.year - low.year >= 40:
        shown = sorted(d for d, _ in counts.most_common(MAX_BARS))
    else:
        shown, at = [], start(low)
        while at and at <= high:
            shown.append(at)
            at = after(at)  # type: ignore[assignment]
    return [{"label": d.isoformat()[:size], "count": counts[d], "only": [
        {"op": "gte", "value": d.isoformat()}, *([{"op": "lt", "value": end.isoformat()}] if (end := after(d)) else [])]}
        for d in shown], len(counts.keys() - set(shown))


def _mixed(about: I.Target, charted: str, found: list[tuple[Any, dict]], view: View) -> str | None:
    """Why the total of a chart may not mean anything. Nothing is said to a reader from whom the currency is hidden:
    with filters of their own, even "more than one" would tell them which objects differ."""
    name = next((p["name"] for p in about.properties if M.CURRENCY.fullmatch(p["name"])), None)
    if name is None or about.hides(view, name):
        return None
    used = {str(v[name]).strip().upper() for _, v in found if _has(v.get(name)) and _has(v.get(charted))}
    return "This mixes amounts in " + ", ".join(sorted(used)) if len(used) > 1 else None
