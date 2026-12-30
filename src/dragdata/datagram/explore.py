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
import secrets
from bisect import bisect_right
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from decimal import Decimal, localcontext
from typing import Any, Literal, NamedTuple

import sqlalchemy as sa
from pydantic import Field, model_serializer, model_validator
from sqlalchemy.engine import Connection

from . import detailed_links as DL
from . import formats
from . import graphops as G
from . import interfaces as I
from . import linked as L
from . import areas, by_value, lists, narrow, places
from . import db as T
from . import measures as M
from .actions import WIDE, ActionError, PropName, _number, _plain, _rounded, _Strict
from .measures import _known, _order
from .row_limits import Rows
from .visibility import View

EVERY_ROW = Rows()
OBJ = T.objects.c
NUMERIC = ("integer", "decimal", "number", "currency")
MAX_STEPS, MAX_CHARTS, MAX_BARS, MAX_EXPORT = 4, 8, 12, 100_000
COUNT_LINKS_UP_TO = 5_000  # objects; beyond that it would take longer than the page itself
SOME = 2_000  # objects
FEW_OF = 5  # a filter that leaves less than a fifth of the objects is answered by reading them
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
            _through(way, about, view, rows))


def _through(way: DL.Way, about: I.Target, view: View, rows: Rows) -> dict:
    return {"name": way.name, "type": about.name, "properties": [{"name": p["name"], "type": p.get("type")} for p in _seen(about, view, rows)]}


def onward(conn: Connection, ws: str, s: Step, before: str, about: I.Target, found: set[str], view: View, rows: Rows) -> tuple[set[str], dict | None]:
    """Where the link of a step leads from ``found``, objects of the type ``before``. With what is in between, for a link with details."""
    if (s.link or "").startswith("dl_"):
        return _over(conn, ws, s, before, found, view, rows)
    if not (ends := leads(conn, ws, s, before)):
        raise ActionError(f"There is no such link to {about.name}")
    return {i for link_type_id, end in ends for i in M.Of._before(conn, ws, link_type_id, end, found, None)}, None


def leads(conn: Connection, ws: str, s: Step, before: str) -> list[tuple[str, str]]:
    """The link types that a step follows from the type or interface ``before``, each with the end that it leads to. A shared link
    of an interface can stand for another one on each type. Not for a link with details."""
    if before.startswith("if_"):
        return [e for x in I.leads(conn, ws).get(before, ()) if (x.name, x.type_id) == (s.link, s.object_type_id) for e in x.ends]
    return [(e.link_type_id, "target" if e.own == "source" else "source") for e in L.ends(G._type_map(conn, ws), G._link_type_map(conn, ws).values(), before)
            if e.link_type_id == s.link and e.type_id == s.object_type_id]


def _walk(conn: Connection, ws: str, steps: list[Step], view: View, rows: Rows, also: list[str] | None = None, start: set[str] | None = None
          ) -> tuple[I.Target, list[tuple[Any, dict]], Counter, list[dict]]:
    """The objects of the last step with their values, those left out, and how many each step found. ``start`` is the only
    objects that the first step may find."""
    given: _Given | None = None if start is None else _Given(start)
    found: list[tuple[Any, dict]] = []
    trail: list[dict] = []
    for i, s in enumerate(steps):
        d, about = _about(conn, ws, s, view)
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
    kind = G._type_map(conn, ws).get(last.id) or {}
    own: set[str | None] = {kind.get("key_property"), kind.get("title_property")}
    if not also and _currency(last, view) not in formulas and (all_ := _whole(conn, ws, x, last, own, view, rows)):
        charts, columns = _shown(conn, ws, x, last, seen, own, all_.held, all_.others, view, lambda c: _paid_in(conn, ws, last, c, view, all_.every or all_.held, rows, all_.either),
                                 all_.listed, all_.every if x.charts is None else None)
        few = None if all_.total > COUNT_LINKS_UP_TO else {*conn.execute(sa.select(OBJ.id).where(*all_.kept)).scalars()}
        return _said(last, x, seen, formulas, names, all_.total, all_.here.left_out, all_.here.trail, all_.compared, columns, charts,
                     [] if x.keep else _links(conn, ws, last.id, few, rows), _page(conn, x, last, names, all_.kept))
    about, here, left_out, trail = _walk(conn, ws, x.steps, view, rows, also)
    there, compared = None, None
    if x.against:
        _, there, there_left_out, there_trail = _walk(conn, ws, x.against, view, rows, also)
        both = len({o.id for o, _ in here} & {o.id for o, _ in there})
        compared = {"total": len(there), "both": both, "here": len(here) - both, "there": len(there) - both,
                    "left_out": dict(there_left_out), "steps": there_trail}
    found = _kept(x, here, there or [])
    either = [*{o.id: (o, v) for o, v in [*here, *(there or [])]}.values()]
    held = {p["name"]: _held(here, p["name"]) for p in seen}
    others = {p["name"]: _held(there, p["name"]) for p in seen} if there is not None else None
    listed = {p["name"]: _held(found, p["name"]) for p in seen} if x.against and x.keep else held
    charts, columns = _shown(conn, ws, x, about, seen, own, held, others, view, lambda c: _mixed(about, c, either, view), listed,
                             {p["name"]: _held(either, p["name"]) for p in seen} if there is not None and x.charts is None else None)
    page = _sorted(found, x, names)[x.page * x.size:(x.page + 1) * x.size]
    links = [] if x.keep else _links(conn, ws, about.id, {o.id for o, _ in found} if len(found) <= COUNT_LINKS_UP_TO else None, rows)
    return _said(about, x, seen, formulas, names, len(found), dict(left_out), trail, compared, columns, charts, links, page)


def _shown(conn: Connection, ws: str, x: Exploration, about: I.Target, seen: list[dict], own: set[str | None], here: dict[str, Held],
           there: dict[str, Held] | None, view: View, mixed: Callable[[str], str | None], listed: dict[str, Held] | None = None, every: dict[str, Held] | None = None) -> tuple[list[dict], list[str]]:
    """The charts, and the names of the columns. ``listed`` has the values of the objects in the list, where these are others than ``here``,
    and ``every`` those of both sets, with an object that is in both once."""
    typed = {p["name"]: p.get("type") for p in seen}
    charts = [c for n in x.charts if n in typed and (c := _chart(n, here[n], there and there[n], typed[n]))] if x.charts is not None else _pick(seen, own, here, there, every)
    charts = [{**c, "warning": w} if c["kind"] == "number" and (w := mixed(c["property"])) else c for c in charts]
    return charts, [n for n in x.columns if n in typed] if x.columns is not None else _columns(
        seen, own, listed or here, formats.listed(conn, ws, view).get(about.id, {}))


def _said(about: I.Target, x: Exploration, seen: list[dict], formulas: list[str], names: set[str], total: int, left_out: dict, trail: list[dict],
          compared: dict | None, columns: list[str], charts: list[dict], links: list[dict], page: list[tuple[Any, dict]]) -> dict:
    return {"type": {"id": about.id, "name": about.name}, "total": total, "left_out": left_out, "steps": trail, "against": compared,
            "properties": [{"name": p["name"], "type": p.get("type"), "formula": p["name"] in formulas} for p in seen],
            "columns": columns, "columns_left_out": len(x.columns or []) - len([n for n in x.columns or [] if n in names]),
            "charts": charts, "links": links,
            "objects": [{"id": o.id, "title": o.title, "type_id": o.object_type_id, "values": [v.get(c) for c in columns]} for o, v in page]}


# --------------------------------------------------------------------------- all objects of a large type
class _Set(NamedTuple):
    """The objects that some steps find, as what the database has to look for."""
    meets: list[Any]
    total: int
    left_out: dict
    trail: list[dict]


class _All(NamedTuple):
    """What a page tells about large sets."""
    here: _Set
    total: int  # objects in the list
    kept: list[Any]  # what these have to meet
    either: list[Any]  # and those of both sets
    held: dict[str, Held]
    compared: dict | None = None
    others: dict[str, Held] | None = None
    listed: dict[str, Held] | None = None
    every: dict[str, Held] | None = None


def _whole(conn: Connection, ws: str, x: Exploration, about: I.Target, own: set[str | None], view: View, rows: Rows) -> _All | None:
    """What a page tells, without reading every object. None for what is read faster at once, such as a small set, and for a
    filter on something else than a few values. SQLite is for small workspaces."""
    if conn.dialect.name != "postgresql" or x.keep == "either":  # these are sorted by their names together, in Python
        return None
    if not any(_many(conn, ws, s, view, rows) for s in {s.object_type_id: s for s in [*x.steps, *(x.against or [])]}.values()):
        return None  # before links are looked up, only to do it again in Python
    here = _set(conn, ws, x.steps, view, rows, alone=not x.against)
    there = _set(conn, ws, x.against, view, rows) if here and x.against else None
    if here is None or (x.against and there is None) or max(t["total"] for t in (*here.trail, *(there.trail if there else []))) <= COUNT_LINKS_UP_TO:
        return None
    # Every record has its own key and title, so they are only read for a chart that somebody asks for. A currency is read for the warning.
    names = [p["name"] for p in about.properties if p["name"] not in own or p["name"] in (x.charts or []) or M.CURRENCY.fullmatch(p["name"])]

    def held(of: by_value.Spread, total: int, *which: int) -> dict[str, Held]:
        each = of(*which)
        return {p["name"]: _weighed(each.get(p["name"], []), total) for p in about.properties}
    if there is None:
        return _All(here, here.total, here.meets, here.meets, held(by_value.spread(conn, about, here.meets, names), here.total, 0))
    # Which of the two sets each object is in: 1, 2, or 3 for both. Each object is then read once for everything that is told.
    k = sa.union_all(*(sa.select(OBJ.id, sa.literal_column(str(n)).label("part")).where(*one.meets) for n, one in ((1, here), (2, there)))).subquery()
    parts = _noted(conn, sa.select(k.c.id, sa.func.sum(k.c.part)).group_by(k.c.id))
    n = dict(conn.execute(sa.select(parts.c.part, sa.func.count()).group_by(parts.c.part)).all())
    of = by_value.spread(conn, about, [], names, parts)
    both, only, other = n.get(3, 0), n.get(1, 0), n.get(2, 0)
    which = {"both": (3,), "here": (1,), "there": (2,)}.get(x.keep or "", (1, 3))
    total = sum(n.get(w, 0) for w in which)
    return _All(here, total, [_in(parts, *which)], [_in(parts)], held(of, here.total, 1, 3), {
        "total": there.total, "both": both, "here": only, "there": other, "left_out": there.left_out, "steps": there.trail},
        held(of, there.total, 2, 3), held(of, total, *which) if x.keep else None, held(of, both + only + other, 1, 2, 3))


def _set(conn: Connection, ws: str, steps: list[Step], view: View, rows: Rows, alone: bool = False) -> _Set | None:
    """Where the steps lead, each worked out by the database from the one before. None if one of them has to be read."""
    meets: list[Any] = []
    trail: list[dict] = []
    counts: dict[bool, int] = {}
    for i, s in enumerate(steps):
        _, about = _about(conn, ws, s, view)
        here = [OBJ.workspace_id == ws, OBJ.object_type_id.in_(about.type_ids), OBJ.status == "active", *([rows.where()] if rows.limited else [])]
        through = None
        if s.link:
            led = _led(conn, ws, s, steps[i - 1].object_type_id, about, meets, view, rows)
            if led is None:
                return None
            here, through = [*here, led[0]], led[1]
        elif len(steps) == 1:
            n_all = _how_many(conn, here)
            if n_all <= COUNT_LINKS_UP_TO:
                return None
            # A small part of them is read faster than the database answers each question about it. How many it is about, is told by some of them.
            worth = narrow.where(conn, about.maps, [(p, op, v) for p, tests in _by_property(about, s.conditions).items() for op, v in tests]) if alone and s.conditions and _simple(about, s.conditions) else None
            if worth is not None and _how_many(conn, [OBJ.id.in_(sa.select(OBJ.id).where(*here).order_by(OBJ.id).limit(SOME)), worth]) < min(n_all, SOME) // FEW_OF:
                return None
        found = _passing(conn, about, s.conditions, here)
        if found is None:
            return None
        counts = {bool(stub): n for stub, n in conn.execute(sa.select(OBJ.is_stub, sa.func.count()).where(*found).group_by(OBJ.is_stub))}
        meets = [*found, OBJ.is_stub.is_(False)]
        trail.append({"type": about.name, "total": counts.get(False, 0), **({"through": through} if through else {})})
    return _Set(meets, trail[-1]["total"], {"referenced_only": n} if (n := counts.get(True)) else {}, trail)


def _passing(conn: Connection, about: I.Target, conditions: list[M.Condition], here: list[Any]) -> list[Any] | None:
    """What the objects in ``here`` have to meet as well, or None if they have to be read for it."""
    if not conditions:
        return here
    if not _simple(about, conditions):
        return None
    asked = _by_property(about, conditions)
    # First those that surely fail are left out, in the way that a question which reads every object does it too.
    worth = narrow.where(conn, about.maps, [(p, op, v) for p, tests in asked.items() for op, v in tests])
    here = here if worth is None else [*here, worth]
    only = by_value.passing(conn, about, here, asked)
    return None if only is None else [*here, only]


def _simple(about: I.Target, conditions: list[M.Condition]) -> bool:
    """Whether each of them is about a value that the object itself holds."""
    return not any(c.link_type_id or c.by_list() or c.part or about.calculated and c.property in about.calculated.ready for c in conditions)


def _by_property(about: I.Target, conditions: list[M.Condition]) -> dict[str, list[tuple[str, Any]]]:
    d = M.MeasureDefinition(kind="metric", name="explored", title="Explored", object_type_id=about.id, conditions=conditions)
    asked: dict[str, list[tuple[str, Any]]] = {}
    for c, v in M._asked(d, T.now().date())[0]:
        asked.setdefault(c.property or "", []).append((c.op, v))
    return asked


def _led(conn: Connection, ws: str, s: Step, before: str, about: I.Target, meets: list[Any], view: View, rows: Rows) -> tuple[Any, dict | None] | None:
    """The same as ``onward`` for the objects of the type ``before`` that meet ``meets``."""
    if (s.link or "").startswith("dl_"):
        way, mid = between(conn, ws, s, before)
        if rows.limited and way.through not in rows.types:
            return None
        _, over = _about(conn, ws, mid, view)
        inside: list[Any] | None = [OBJ.workspace_id == ws, OBJ.status == "active", _in(_linked(conn, ws, way.near, way.near_own, meets)), *([rows.where()] if rows.limited else [])]
        if s.details:
            inside = _passing(conn, over, s.details, [*(inside or []), OBJ.object_type_id.in_(over.type_ids), OBJ.is_stub.is_(False)])
        return None if inside is None else (_in(_linked(conn, ws, way.far, "target" if way.far_own == "source" else "source", inside)), _through(way, over, view, rows))
    ends = leads(conn, ws, s, before)
    return (sa.or_(*(_in(_linked(conn, ws, link_type_id, end, meets)) for link_type_id, end in ends)), None) if ends else None


def _linked(conn: Connection, ws: str, link_type_id: str, own: str, to: list[Any]) -> sa.Table:
    """The objects at the end ``own`` of a link that leads to one of the objects that meet ``to``."""
    k = T.links.c
    a, b = (k.source_id, k.target_id) if own == "source" else (k.target_id, k.source_id)
    return _noted(conn, sa.select(a).distinct().join(T.objects, OBJ.id == b).where(k.workspace_id == ws, k.link_type_id == link_type_id, k.status == "active", *to))


def _noted(conn: Connection, ids: Any) -> sa.Table:
    """Ids that the questions after this one use, in a table that is gone when the connection is done. The database works each
    set out once, and knows how large it is, without which it may choose a way that takes minutes."""
    t = sa.Table(f"explored_{secrets.token_hex(6)}", sa.MetaData(), sa.Column("id", sa.Text), sa.Column("part", sa.Integer), prefixes=["TEMPORARY"], postgresql_on_commit="DROP")
    t.create(conn)
    conn.execute(t.insert().from_select(["id", "part"][:len(ids.selected_columns)], ids))
    conn.exec_driver_sql(f"ANALYZE {t.name}")
    return t


def _in(t: sa.Table, *parts: int) -> Any:
    return sa.exists().where(t.c.id == OBJ.id, *([t.c.part.in_(parts)] if parts else []))


def _many(conn: Connection, ws: str, s: Step, view: View, rows: Rows) -> bool:
    """Whether there are more objects of the type of this step than are read at once."""
    here = [OBJ.workspace_id == ws, OBJ.object_type_id.in_(_about(conn, ws, s, view)[1].type_ids), OBJ.status == "active", *([rows.where()] if rows.limited else [])]
    return conn.execute(sa.select(OBJ.id).where(*here).offset(max(COUNT_LINKS_UP_TO, 0)).limit(1)).first() is not None


def _how_many(conn: Connection, meets: list[Any]) -> int:
    return conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(*meets)).scalar() or 0


def _weighed(values: Tally, total: int) -> Held:
    full = [(v, n) for v, n in values if _has(v)]
    return full, total - sum(n for _, n in full)


def _page(conn: Connection, x: Exploration, about: I.Target, names: set[str], here: list[Any]) -> list[tuple[Any, dict]]:
    """One page of the list."""
    order = (OBJ.title, OBJ.id)
    if not x.sort or x.sort not in names:
        found = conn.execute(sa.select(*M._READ).where(*here).order_by(*order).offset(x.page * x.size).limit(x.size)).all()
        return [(o, about.read(o.object_type_id, o.properties)) for o in found]
    ids = by_value.in_order(conn, about, x.sort, here, order, _order, x.descending, x.page * x.size, x.size)
    by_id = {o.id: o for o in conn.execute(sa.select(*M._READ).where(OBJ.id.in_(ids)))}
    return [(o, about.read(o.object_type_id, o.properties)) for i in ids if (o := by_id.get(i))]


def _paid_in(conn: Connection, ws: str, about: I.Target, charted: str, view: View, held: dict[str, Held], rows: Rows, here: list[Any]) -> str | None:
    """The same as ``_mixed`` over all objects. The currency of each amount is only looked at if there are several."""
    name = _currency(about, view)
    if name is None or len({str(v).strip().upper() for v, _ in held[name][0]}) < 2:
        return None
    return _mix({str(a.props[name]).strip().upper() for a in by_value.read(conn, ws, about, [name, charted], rows, sa.and_(*here))
                 if not a.is_stub and _has(a.props.get(name)) and _has(a.props.get(charted))})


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
def _links(conn: Connection, ws: str, type_id: str, ids: set[str] | None, rows: Rows) -> list[dict]:
    """Where the links of these objects lead, with how many objects are there, or without if ``ids`` is None."""
    if type_id.startswith("if_"):  # nobody gets here who sees only some objects, see ``_only_theirs``
        return [{"link": x.name, "name": x.name, "type_id": x.type_id, "type": x.type_name,
                 "count": None if ids is None else len({i for link_type_id, end in x.ends for i in M.Of._before(conn, ws, link_type_id, end, ids, None, known=True)})}
                for x in I.leads(conn, ws).get(type_id, ())]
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


Tally = list[tuple[Any, int]]  # each value once with how often it is there
Held = tuple[Tally, int]  # the values that a property has on some objects, a list as one value, and how many have none


def _held(found: list[tuple[Any, dict]], name: str) -> Held:
    full = _tally((x, 1) for _, v in found if _has(x := v.get(name)))
    return full, len(found) - sum(n for _, n in full)


def _tally(values: Iterable[tuple[Any, int]]) -> Tally:
    """Most columns repeat a few values many times, and reading a text as a number or a date is what takes long."""
    first: dict[Any, Any] = {}
    counts: Counter = Counter()
    for v, n in values:
        k = (v.__class__, v) if v.__class__ in _PLAIN else (v.__class__, repr(v))  # 1, 1.0 and True are equal, but not the same
        if k not in first:
            first[k] = v
        counts[k] += n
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


def _pick(seen: list[dict], own: set[str | None], here: dict[str, Held], there: dict[str, Held] | None = None, every: dict[str, Held] | None = None) -> list[dict]:
    """Charts of the properties that say something about the whole: not names or keys, where every object has its own,
    and not text that a program wrote for another one."""
    out = []
    for p in seen:
        if lists.fields(p.get("type")) or p["name"] in own:
            continue
        tally = _tally((x, n) for v, n in (every or here)[p["name"]][0] for x in lists.each(v))
        values, total = [v for v, _ in tally], sum(n for _, n in tally)
        different = len({str(v).casefold() for v in values})
        kind = _kind_of(values, p.get("type"))
        if different < 2 or (kind == "text" and different > max(MAX_BARS, total // 2)):
            continue
        if kind == "text" and (different == total or any(str(v).startswith(("{", "[")) for v in values)):
            continue
        out.append(_chart(p["name"], here[p["name"]], there and there[p["name"]], p.get("type")))
    return [c for c in out if c][:6]


def _columns(seen: list[dict], own: set[str | None], held: dict[str, Held], shown: dict[str, dict]) -> list[str]:
    """Up to six properties that most of these objects have. Those that an editor put first come first."""
    full = {p["name"]: n for p in seen if p["name"] not in own and (n := sum(n for _, n in held[p["name"]][0]))}
    place = {p["name"]: {"first": 0, "last": 2}.get(shown.get(p["name"], {}).get("place"), 1) for p in seen}
    best = sorted(full, key=lambda n: (place[n], -full[n]))[:6]
    return sorted((n for n in full if n in best), key=lambda n: place[n])


def _chart(name: str, here: Held, there: Held | None = None, typed: str | None = None) -> dict | None:
    """With ``there``, the same bars are counted for both sets. An object with a list is in the bar of each of its values."""
    if lists.fields(typed):  # each value has several fields, and a bar is about one thing
        return None
    own, other = (_tally((x, n) for v, n in held[0] for x in _once(v)) for held in (here, there or ([], 0)))
    all_ = _tally([*own, *other])
    if not all_:
        return None
    without, others = here[1], there[1] if there else 0
    kind = _kind_of([v for v, _ in all_], typed)
    with localcontext(WIDE):
        if kind == "place":
            bars, more = places.marks([v for v, n in all_ for _ in range(n)]), sum(n for v, n in all_ if not places.point(v))
        elif kind == "area":
            bars, more = areas.marks([v for v, n in all_ for _ in range(n)])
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
    """The most common values. Two spellings that a filter takes as equal are one bar, under the more common one."""
    # Values that are as common as each other are in the order of the alphabet, so that reading them in another order changes nothing.
    said: dict[Any, list[tuple[int, str, str, Any]]] = {}
    for v, n in values:
        said.setdefault(_key(v), []).append((-n, str(v), type(v).__name__, v))
    most = sorted(((-sum(s[0] for s in of), min(of, key=lambda s: s[:3])[3]) for of in said.values()), key=lambda x: (-x[0], str(x[1]).casefold(), str(x[1])))
    return [{"label": v, "count": c, "only": [{"op": "eq", "value": v}]} for c, v in most[:MAX_BARS]], max(0, len(most) - MAX_BARS)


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
        shown = sorted(sorted(counts, key=lambda d: (-counts[d], d))[:MAX_BARS])  # the first ones where years are alike, however they were read
    else:
        shown, at = [], start(low)
        while at and at <= high:
            shown.append(at)
            at = after(at)  # type: ignore[assignment]
    return [{"label": d.isoformat()[:size], "count": counts[d], "only": [
        {"op": "gte", "value": d.isoformat()}, *([{"op": "lt", "value": end.isoformat()}] if (end := after(d)) else [])]}
        for d in shown], len(counts.keys() - set(shown))


def _currency(about: I.Target, view: View) -> str | None:
    """The property with the currency of the amounts. None if it is hidden: with filters of their own, even "more than one" would
    tell a reader which objects differ."""
    name = next((p["name"] for p in about.properties if M.CURRENCY.fullmatch(p["name"])), None)
    return None if name is None or about.hides(view, name) else name


def _mixed(about: I.Target, charted: str, found: list[tuple[Any, dict]], view: View) -> str | None:
    """Why the total of a chart may not mean anything."""
    name = _currency(about, view)
    return _mix({str(v[name]).strip().upper() for _, v in found if _has(v.get(name)) and _has(v.get(charted))}) if name else None


def _mix(used: set[str]) -> str | None:
    return "This mixes amounts in " + ", ".join(sorted(used)) if len(used) > 1 else None
