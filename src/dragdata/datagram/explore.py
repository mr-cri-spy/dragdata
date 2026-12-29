"""Explore: narrow down the objects of a type step by step, see how their values are spread, and go on to what they are linked to.

Nothing is stored. The objects are found by the same code as those of a metric, so an exploration that is saved as a
metric has the same objects. A reader gets no chart, column or condition on a property that is hidden from them.
Two sets of one type can be compared: how many are in both, how their values differ, and which are in only one of them.

Someone who sees only some objects explores those and nothing else: every step, and every record between two steps, is one
of theirs, so no count, bar or list tells of another one.
"""
from __future__ import annotations

import csv
import io
import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import Any, Literal

from pydantic import Field, model_serializer, model_validator
from sqlalchemy.engine import Connection

from . import detailed_links as DL
from . import formats
from . import graphops as G
from . import interfaces as I
from . import linked as L
from . import areas, lists, places
from . import measures as M
from .actions import WIDE, ActionError, PropName, _number, _plain, _rounded, _Strict
from .measures import _known, _order
from .row_limits import Rows
from .visibility import View

EVERY_ROW = Rows()
NUMERIC = ("integer", "decimal", "number", "currency")
MAX_STEPS, MAX_CHARTS, MAX_BARS, MAX_EXPORT = 4, 8, 12, 100_000
COUNT_LINKS_UP_TO = 5_000  # objects; beyond that it would take longer than the page itself
_DAY = re.compile(r"\d{4}-\d\d-\d\d")
_PLAIN = frozenset((str, int, float, bool))


class Step(_Strict):
    object_type_id: str = Field(max_length=40)
    link: str | None = Field(default=None, max_length=40)  # the link type that leads here from the step before
    conditions: list[M.Condition] = Field(default_factory=list, max_length=20)
    details: list[M.Condition] = Field(default_factory=list, max_length=20)  # on the records in between, for a link with details
    back: bool = False  # against its direction, where both ends are of the same type

    @model_validator(mode="after")
    def _about_a_link(self) -> Step:
        if (self.details or self.back) and not (self.link or "").startswith("dl_"):
            raise ValueError("only a link with details has records in between")
        if any(c.by_list() for c in (*self.conditions, *self.details)):
            raise ValueError("a saved query or a function can filter a metric or a rule, not an Explore page")
        return self

    @model_serializer(mode="wrap")
    def _said(self, plain: Any) -> dict:
        """Without what is not used, so that an older version can still read a saved one."""
        return {k: v for k, v in plain(self).items() if v or k not in ("details", "back")}


class Exploration(_Strict):
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    against: list[Step] | None = Field(default=None, min_length=1, max_length=MAX_STEPS)  # the set to compare with
    keep: Literal["both", "here", "there", "either"] | None = None  # which objects to list; "here" and "there" are those in only one set
    columns: list[PropName] | None = Field(default=None, max_length=20)  # None: chosen here
    charts: list[PropName] | None = Field(default=None, max_length=MAX_CHARTS)  # None: chosen here
    sort: PropName | None = None
    descending: bool = False
    page: int = Field(default=0, ge=0, le=100_000)
    size: int = Field(default=25, ge=1, le=100)

    @model_validator(mode="after")
    def _shape(self) -> Exploration:
        for steps in (self.steps, self.against or []):
            if steps and (steps[0].link or any(s.link is None for s in steps[1:])):
                raise ValueError("every step after the first one needs the link that leads to it")
        if self.against and self.against[-1].object_type_id != self.steps[-1].object_type_id:
            raise ValueError("two sets can only be compared if they are of the same type")
        if self.keep and not self.against:
            raise ValueError("there is no set to compare with")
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


def between(conn: Connection, ws: str, s: Step, before: str | None = None) -> tuple[DL.Way, Step]:
    """The link with details that leads to a step, and its records in between as a step of their own."""
    found = [w for w in DL.ways(conn, ws) if w.id == s.link and w.to_type == s.object_type_id and before in (None, w.from_type)]
    way = next((w for w in found if w.back == s.back), found[0] if found else None)
    if way is None:
        raise ActionError("A link with details that this uses is not there, or leads somewhere else")
    return way, Step.model_construct(object_type_id=way.through, link=None, conditions=s.details, details=[], back=False)


def _only_theirs(x: Exploration, rows: Rows) -> None:
    """Refuse what would tell someone who sees only some objects about the others."""
    if not rows.limited:
        return
    for s in (*x.steps, *(x.against or [])):
        if s.object_type_id not in rows.types:
            raise ActionError("You do not see objects of this kind", 404)
        if any(c.link_type_id for c in (*s.conditions, *s.details)):
            raise ActionError("A filter that counts links is not available to you, because it would count objects that you do not see", 403)


def _over(conn: Connection, ws: str, s: Step, before: str, found: set[str], view: View, rows: Rows) -> tuple[set[str], dict]:
    """Where a link with details leads from ``found``, and what is in between."""
    way, mid = between(conn, ws, s, before)
    if rows.limited and way.through not in rows.types:
        raise ActionError("This link goes through objects that you do not see", 404)
    d, about = _about(conn, ws, mid, view)
    ids = rows.among(conn, ws, M.Of._before(conn, ws, way.near, way.near_own, found, None))
    if s.details:
        ids = {o.id for o, _ in M._matching(conn, ws, d, about, Counter(), also=[], of=_Given(ids), seen=rows)}
    return (M.Of._before(conn, ws, way.far, "target" if way.far_own == "source" else "source", ids, None),
            {"name": way.name, "type": about.name, "properties": [{"name": p["name"], "type": p.get("type")} for p in _seen(about, view, rows)]})


def onward(conn: Connection, ws: str, s: Step, before: str, about: I.Target, found: set[str], view: View, rows: Rows) -> tuple[set[str], dict | None]:
    """Where the link of a step leads from ``found``, objects of the type ``before``. With what is in between, for a link with details."""
    if about.is_interface:
        raise ActionError(f"{about.name} is an interface. Choose one object type to follow its links")
    if (s.link or "").startswith("dl_"):
        return _over(conn, ws, s, before, found, view, rows)
    end = next((e for e in L.ends(G._type_map(conn, ws), G._link_type_map(conn, ws).values(), before) if e.link_type_id == s.link and e.type_id == about.id), None)
    if end is None:
        raise ActionError(f"There is no such link to {about.name}")
    return M.Of._before(conn, ws, end.link_type_id, "target" if end.own == "source" else "source", found, None), None


def _walk(conn: Connection, ws: str, steps: list[Step], view: View, rows: Rows, also: list[str] | None = None, start: set[str] | None = None
          ) -> tuple[I.Target, list[tuple[Any, dict]], Counter, list[dict]]:
    """The objects of the last step with their values, those left out, and how many each step found. ``start`` is the only
    objects that the first step may find."""
    given: _Given | None = None if start is None else _Given(start)
    found: list[tuple[Any, dict]] = []
    trail: list[dict] = []
    for i, s in enumerate(steps):
        d, about = _about(conn, ws, s, view)
        if about.is_interface and len(steps) > 1:
            raise ActionError(f"{about.name} is an interface. Choose one object type to follow its links")
        over = None
        if s.link:
            ids, over = onward(conn, ws, s, steps[i - 1].object_type_id, about, {o.id for o, _ in found}, view, rows)
            given = _Given(ids)
        last = i == len(steps) - 1
        left_out: Counter = Counter()
        want = [p for p in also or [] if p in _known(about)] if last else []
        found = [*M._matching(conn, ws, d, about, left_out, also=want, of=given, seen=rows)]
        trail.append({"type": about.name, "total": len(found), **({"through": over} if over else {})})
    return about, found, left_out, trail


def _kept(x: Exploration, here: list[tuple[Any, dict]], there: list[tuple[Any, dict]]) -> list[tuple[Any, dict]]:
    ours, theirs = {o.id for o, _ in here}, {o.id for o, _ in there}
    if x.keep == "both":
        return [r for r in here if r[0].id in theirs]
    if x.keep == "here":
        return [r for r in here if r[0].id not in theirs]
    rest = [r for r in there if r[0].id not in ours]
    if x.keep == "there":
        return rest
    return sorted([*here, *rest], key=lambda r: ((r[0].title or "").casefold(), r[0].id)) if x.keep == "either" else here


def _find(conn: Connection, ws: str, x: Exploration, view: View, also: list[str] | None = None, rows: Rows = EVERY_ROW) -> tuple[I.Target, list[tuple[Any, dict]]]:
    """The objects that are listed, which is what an export and an action take."""
    about, here, _, _ = _walk(conn, ws, x.steps, view, rows, also)
    return about, _kept(x, here, _walk(conn, ws, x.against, view, rows, also)[1]) if x.against and x.keep else here


def _seen(about: I.Target, view: View, rows: Rows = EVERY_ROW) -> list[dict]:
    known = _known(about)
    if rows.limited and (made := about.calculated):  # a formula over linked records counts also those they do not see
        known -= {n for n in made.ready if made.linked_of([n])}
    return [p for p in about.properties if p["name"] in known and not about.hides(view, p["name"])]


def run(conn: Connection, ws: str, x: Exploration, view: View, rows: Rows = EVERY_ROW) -> dict:
    _only_theirs(x, rows)
    _, last = _about(conn, ws, x.steps[-1], view)
    seen = _seen(last, view, rows)
    names = {p["name"] for p in seen}
    formulas = [n for n in (last.calculated.ready if last.calculated else {}) if n in names]
    asked = {*(x.columns or []), *(x.charts or []), *([x.sort] if x.sort else [])}
    also = [n for n in formulas if n in asked or None in (x.columns, x.charts)]
    about, here, left_out, trail = _walk(conn, ws, x.steps, view, rows, also)
    there, compared = None, None
    if x.against:
        _, there, there_left_out, there_trail = _walk(conn, ws, x.against, view, rows, also)
        both = len({o.id for o, _ in here} & {o.id for o, _ in there})
        compared = {"total": len(there), "both": both, "here": len(here) - both, "there": len(there) - both,
                    "left_out": dict(there_left_out), "steps": there_trail}
    found = _kept(x, here, there or [])
    either = [*{o.id: (o, v) for o, v in [*here, *(there or [])]}.values()]
    kind = G._type_map(conn, ws).get(about.id) or {}
    own: set[str | None] = {kind.get("key_property"), kind.get("title_property")}
    typed = {p["name"]: p.get("type") for p in seen}
    charts = [c for n in x.charts if n in names and (c := _chart(n, here, there, typed[n]))] if x.charts is not None else _pick(seen, own, here, there)
    charts = [{**c, "warning": w} if c["kind"] == "number" and (w := _mixed(about, c["property"], either, view)) else c for c in charts]
    columns = [n for n in x.columns if n in names] if x.columns is not None else _columns(seen, own, found, formats.listed(conn, ws, view).get(about.id, {}))
    page = _sorted(found, x, names)[x.page * x.size:(x.page + 1) * x.size]
    return {"type": {"id": about.id, "name": about.name}, "total": len(found), "left_out": dict(left_out), "steps": trail, "against": compared,
            "properties": [{"name": p["name"], "type": p.get("type"), "formula": p["name"] in formulas} for p in seen],
            "columns": columns, "columns_left_out": len(x.columns or []) - len([n for n in x.columns or [] if n in names]),
            "charts": charts, "links": [] if about.is_interface or x.keep else _links(conn, ws, about.id, found, rows),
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
    about, found = _find(conn, ws, x, view, [*columns, *([x.sort] if x.sort and x.sort in names else [])])
    if len(found) > MAX_EXPORT:
        raise ActionError(f"These are more than {MAX_EXPORT:,} objects. Add a filter first")
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([_cell(c) for c in ("Name", *columns)])
    w.writerows([_cell(o.title), *(_cell(v.get(c)) for c in columns)] for o, v in _sorted(found, x, set(names)))
    return out.getvalue(), len(found)


def _cell(v: Any) -> Any:
    """A text that a spreadsheet would run as a formula is kept a text."""
    v = lists.text(v)
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


# --------------------------------------------------------------------------- what is linked
def _links(conn: Connection, ws: str, type_id: str, found: list[tuple[Any, dict]], rows: Rows) -> list[dict]:
    """Where the links of these objects lead, with how many objects are there."""
    ids = {o.id for o, _ in found} if len(found) <= COUNT_LINKS_UP_TO else None
    return [{"link": e.link_type_id, "name": e.link, "type_id": e.type_id, "type": e.type_name,
             "count": None if ids is None else len(rows.among(conn, ws, M.Of._before(conn, ws, e.link_type_id, "target" if e.own == "source" else "source", ids, None, known=True)))}
            for e in L.ends(G._type_map(conn, ws), list(G._link_type_map(conn, ws).values()), type_id) if not rows.limited or e.type_id in rows.types] + _detailed(conn, ws, type_id, ids, rows)


def _detailed(conn: Connection, ws: str, type_id: str, ids: set[str] | None, rows: Rows) -> list[dict]:
    types = G._type_map(conn, ws)
    return [{"link": w.id, "name": w.name, "type_id": w.to_type, "type": types[w.to_type]["name"], "through": types[w.through]["name"], "back": w.back,
             "count": None if ids is None else len(rows.among(conn, ws, M.Of._before(conn, ws, w.far, "target" if w.far_own == "source" else "source",
                                                                rows.among(conn, ws, M.Of._before(conn, ws, w.near, w.near_own, ids, None)), None, known=True)))}
            for w in DL.ways(conn, ws, type_id) if not rows.limited or {w.through, w.to_type} <= rows.types]


# --------------------------------------------------------------------------- charts
def _has(v: Any) -> bool:
    return v not in (None, "")


Tally = list[tuple[Any, int]]  # each value once with how often it is there, in the order in which they first came


def _tally(values: Iterable[Any]) -> Tally:
    """Most columns repeat a few values many times, and reading a text as a number or a date is what takes long."""
    first: dict[Any, Any] = {}
    counts: Counter = Counter()
    for v in values:
        k = (v.__class__, v) if v.__class__ in _PLAIN else (v.__class__, repr(v))  # 1, 1.0 and True are equal, but not the same
        if k not in first:
            first[k] = v
        counts[k] += 1
    return [(v, counts[k]) for k, v in first.items()]


def _kind(values: list[Any], typed: str | None = None) -> str:
    """``typed`` is the type of the property. An amount can be stored as text, "81066.00", so that no digit is lost."""
    if (lists.element(typed) or typed) == places.KIND and any(map(places.point, values)) or places.all_places(values):
        return "place"
    if typed == areas.KIND and any(map(areas.shape, values)):
        return "area"
    if any(isinstance(v, str) and not _exact(v) for v in values):
        typed = None
    plain = (int, float, Decimal, str) if typed in NUMERIC else (int, float, Decimal)
    if values and all(isinstance(v, plain) and _number(v) is not None for v in values):  # else a filter takes them as text
        return "number"
    return "date" if values and all(isinstance(v, str) and _is_day(v) for v in values) else "text"


def _kind_of(values: list[Any], typed: str | None) -> str:
    """The same for the values of all lists together. They are words, or places on a map."""
    one = lists.element(typed)
    return _kind(values, typed) if one in (None, places.KIND) else "text"


def _exact(v: str) -> bool:
    """Whether a browser can take the number and send it back unchanged, as a filter does. A float keeps 15 digits."""
    n = _number(v)
    return n is not None and abs(n.adjusted()) <= 15 and len("".join(map(str, n.as_tuple().digits)).strip("0")) <= 15


def _is_day(v: str) -> bool:
    if not _DAY.match(v):
        return False
    try:
        return bool(date.fromisoformat(v[:10]))
    except ValueError:
        return False


def _pick(seen: list[dict], own: set[str | None], here: list[tuple[Any, dict]], there: list[tuple[Any, dict]] | None = None) -> list[dict]:
    """Charts of the properties that say something about the whole: not names or keys, where every object has its own,
    and not text that a program wrote for another one."""
    out = []
    found = [*{o.id: (o, v) for o, v in [*here, *(there or [])]}.values()]
    for p in seen:
        if lists.fields(p.get("type")) or p["name"] in own:
            continue
        tally = _tally(lists.flat(v[p["name"]] for _, v in found if _has(v.get(p["name"]))))
        values, total = [v for v, _ in tally], sum(n for _, n in tally)
        different = len({str(v).casefold() for v in values})
        kind = _kind_of(values, p.get("type"))
        if different < 2 or (kind == "text" and different > max(MAX_BARS, total // 2)):
            continue
        if kind == "text" and (different == total or any(str(v).startswith(("{", "[")) for v in values)):
            continue
        out.append(_chart(p["name"], here, there, p.get("type")))
    return [c for c in out if c][:6]


def _columns(seen: list[dict], own: set[str | None], found: list[tuple[Any, dict]], shown: dict[str, dict]) -> list[str]:
    """Up to six properties that most of these objects have. Those that an editor put first come first."""
    full = {p["name"]: n for p in seen if p["name"] not in own and (n := sum(_has(v.get(p["name"])) for _, v in found))}
    place = {p["name"]: {"first": 0, "last": 2}.get(shown.get(p["name"], {}).get("place"), 1) for p in seen}
    best = sorted(full, key=lambda n: (place[n], -full[n]))[:6]
    return sorted((n for n in full if n in best), key=lambda n: place[n])


def _chart(name: str, here: list[tuple[Any, dict]], there: list[tuple[Any, dict]] | None = None, typed: str | None = None) -> dict | None:
    """With ``there``, the same bars are counted for both sets. An object with a list is in the bar of each of its values."""
    ours, theirs = ([x for _, v in found if _has(v.get(name)) for x in _once(v[name])] for found in (here, there or []))
    if lists.fields(typed):  # each value has several fields, and a bar is about one thing
        return None
    without, others = (sum(not _has(v.get(name)) for _, v in found) for found in (here, there or []))
    values = [*ours, *theirs]
    if not values:
        return None
    all_, own, other = _tally(values), _tally(ours), _tally(theirs)
    kind = _kind_of([v for v, _ in all_], typed)
    with localcontext(WIDE):
        if kind == "place":
            bars, more = places.marks(values), sum(n for v, n in all_ if not places.point(v))
        elif kind == "area":
            bars, more = areas.marks(values)
        else:
            bars, more = {"number": _numbers, "date": _dates, "text": _texts}[kind](all_)
        if there is not None:
            bars = [{**b, "count": n, "other": m} for b, n, m in zip(bars, _count(kind, bars, own), _count(kind, bars, other), strict=True)]
        out = {"property": name, "kind": kind, "bars": bars, "more": more, "without": without}
        if kind == "number":
            out |= _sums(own)
        if there is not None:
            out["other"] = {"without": others, **(_sums(other) if kind == "number" else {})}
    return out


def _once(v: Any) -> list:
    """The values of one object, each bar once: a list can hold "1" and "1.0", which a filter takes as equal."""
    return [*{_key(x): x for x in reversed(v)}.values()][::-1] if isinstance(v, list) else [v]


def _sums(values: Tally) -> dict:
    if not values:
        return {"sum": None, "avg": None, "min": None, "max": None}
    ns = [(_number(v) or Decimal(0), n) for v, n in values]
    total = sum((x * n for x, n in ns), Decimal(0))
    low, high = min(x for x, _ in ns), max(x for x, _ in ns)
    return {"sum": _plain(total), "avg": _plain(_rounded(total / sum(n for _, n in ns), "0.0001")), "min": _plain(low), "max": _plain(high)}


def _added(pairs: Iterable[tuple[Any, int]]) -> Counter:
    out: Counter = Counter()
    for k, n in pairs:
        out[k] += n
    return out


def _count(kind: str, bars: list[dict], values: Tally) -> list[int]:
    """How many of the values are in each bar. The bars were made from these values and those of the other set."""
    if kind == "number" and "to" in bars[0]:
        starts = [_number(b["label"]) or Decimal(0) for b in bars]
        at = _added((bisect_right(starts, _number(v) or Decimal(0)) - 1, n) for v, n in values)
        return [at[i] for i in range(len(bars))]
    if kind == "date":
        size = len(bars[0]["label"])
        of = _added((v[:size], n) for v, n in values)
        return [of[b["label"]] for b in bars]
    if kind == "place":
        return [sum(n for v, n in values for o in b["only"] if M.compare(v, o["op"], o["value"])) for b in bars]
    same = _added((_key(v), n) for v, n in values)
    return [same[_key(b["label"])] for b in bars]


def _key(v: Any) -> Any:
    """Two values that a filter takes as equal have the same key."""
    n = _number(v)
    return str(v).casefold() if n is None else n


def _texts(values: Tally) -> tuple[list[dict], int]:
    """The most common values. Two spellings that a filter takes as equal are one bar."""
    first: dict[Any, Any] = {}
    counts: Counter = Counter()
    for v, n in values:
        k = _key(v)
        first.setdefault(k, v)
        counts[k] += n
    return [{"label": first[k], "count": c, "only": [{"op": "eq", "value": first[k]}]} for k, c in counts.most_common(MAX_BARS)], max(0, len(counts) - MAX_BARS)


def _numbers(values: Tally) -> tuple[list[dict], int]:
    """At most twelve ranges of the same round width."""
    ns = [(_number(v) or Decimal(0), n) for v, n in values]
    low, high = min(x for x, _ in ns), max(x for x, _ in ns)
    if low == high:
        return [{"label": _plain(low), "count": sum(n for _, n in ns), "only": [{"op": "eq", "value": _plain(low)}]}], 0
    size = Decimal(10) ** ((high - low) / 8).adjusted()
    step = next(s for m in (1, 2, 5, 10, 20) if high // (s := size * m) - low // s < MAX_BARS and (high - low) / s <= 9)
    # // cuts towards zero, which would put -5 and 5 in one range.
    def at(n: Decimal) -> int:
        return int((n / step).to_integral_value(rounding="ROUND_FLOOR"))
    counts = _added((at(x), n) for x, n in ns)
    out = []
    for i in range(at(low), at(high) + 1):
        a, b = _plain(step * i), _plain(step * (i + 1))
        out.append({"label": a, "to": b, "count": counts[i], "only": [{"op": "gte", "value": a}, {"op": "lt", "value": b}]})
    return out, 0


def _dates(values: Tally) -> tuple[list[dict], int]:
    """Days, months or years, whichever gives a readable number of bars, with the empty ones in between.

    Dates such as 9999-12-31 stand for "no end", so over a long span only years that occur are shown."""
    days = _added((date.fromisoformat(v[:10]), n) for v, n in values)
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
    counts = _added((start(d), n) for d, n in days.items())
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
