"""Dashboards: a page that a team puts together from saved metrics, rules, lists of objects and notes.

A dashboard stores what to show and never a number. Each reader gets their own numbers, worked out when they open it,
so a property hidden from them stays hidden here too. A filter, such as one city, narrows every tile whose objects have
that property. A tile that it cannot narrow says so, instead of showing a total that looks filtered.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import actions as AX
from . import db as T
from . import formulas as F
from . import interfaces as I
from . import measures as M
from .actions import ActionError, Name, PropName, Scalar, _number, _Strict
from .past import end_of
from .row_limits import values_of
from .visibility import View

D = T.dashboards
MAX_TILES, MAX_PER_WORKSPACE, MAX_ROWS = 16, 50, 50


class Tile(_Strict):
    kind: Literal["number", "chart", "list", "note"]
    title: str = Field(default="", max_length=120)
    width: Literal[1, 2, 3] = 1  # of the three columns of the page
    measure: Name | None = None  # of a number, a chart, or a list of the objects behind it
    trend: bool = False
    object_type_id: str | None = Field(default=None, max_length=40)  # a list of every object of one type
    columns: list[PropName] = Field(default_factory=list, max_length=8)
    sort: PropName | None = None
    descending: bool = False
    rows: int = Field(default=10, ge=1, le=MAX_ROWS)
    action: Name | None = None  # offered next to each object of a list
    text: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def _shape(self) -> Tile:
        if self.kind == "note":
            if not self.text.strip():
                raise ValueError("write something in the note")
        elif self.kind == "list":
            if (self.measure is None) == (self.object_type_id is None):
                raise ValueError("a list shows the objects of one type, or of one metric or rule")
        elif self.measure is None:
            raise ValueError("choose a metric or rule")
        return self


class DashboardBody(_Strict):
    name: str = Field(min_length=1, max_length=80)
    tiles: list[Tile] = Field(max_length=MAX_TILES)
    filters: list[PropName] = Field(default_factory=list, max_length=5)  # properties to choose a value of
    version: int | None = None  # the one this edit started from

    @model_validator(mode="after")
    def _shape(self) -> DashboardBody:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("give the dashboard a name")
        if len(set(self.filters)) < len(self.filters):
            raise ValueError("a filter is listed twice")
        return self


class Chosen(_Strict):
    property: PropName
    value: Scalar | None  # None stands for objects without a value

    def condition(self) -> M.Condition:
        return M.Condition(property=self.property, op="is_empty") if self.value is None else \
            M.Condition(property=self.property, op="eq", value=self.value)


# --------------------------------------------------------------------------- saved dashboards
def listed(conn: Connection, ws: str) -> list[dict]:
    return [{"id": r.id, "name": r.name} for r in conn.execute(
        sa.select(D.c.id, D.c.name).where(D.c.workspace_id == ws).order_by(sa.func.lower(D.c.name), D.c.id))]


def _row(conn: Connection, ws: str, did: str, change: bool = False) -> Any:
    q = sa.select(D).where(D.c.workspace_id == ws, D.c.id == did)
    row = conn.execute(q.with_for_update() if change else q).first()
    if row is None:
        raise ActionError("Dashboard not found", 404)
    return row


def save(conn: Connection, ws: str, did: str | None, body: DashboardBody, view: View, user: dict) -> str:
    have = conn.execute(sa.select(D.c.id, D.c.name).where(D.c.workspace_id == ws)).all()
    if any(r.id != did and r.name.casefold() == body.name.casefold() for r in have):
        raise ActionError(f"There is already a dashboard called {body.name}", 409)
    known: set[str] = set()
    for t in body.tiles:
        if t.kind != "note":
            known |= _check(conn, ws, t, view)
    if lost := [p for p in body.filters if p not in known]:
        raise ActionError(f"No tile is about objects with a property {lost[0]!r}")
    values = {"name": body.name, "definition": body.model_dump(mode="json", include={"tiles", "filters"}),
              "updated_by": user["id"], "updated_at": T.now()}
    if did:
        old = _row(conn, ws, did, change=True)
        if body.version != old.version:
            raise ActionError("Someone else changed this dashboard meanwhile. Reload it, and make your change again", 409)
        conn.execute(D.update().where(D.c.id == did).values(version=old.version + 1, **values))
        return did
    if len(have) >= MAX_PER_WORKSPACE:
        raise ActionError(f"A workspace can have {MAX_PER_WORKSPACE} dashboards", 409)
    did = T.new_id("db")
    conn.execute(D.insert().values(id=did, workspace_id=ws, version=1, created_by=user["id"], created_at=T.now(), **values))
    return did


def delete(conn: Connection, ws: str, did: str) -> str:
    row = _row(conn, ws, did)
    conn.execute(D.delete().where(D.c.id == did))
    return row.name


def _definition(conn: Connection, ws: str, t: Tile) -> M.MeasureDefinition:
    """The metric or rule behind a tile. A list of a whole type is a count of it."""
    if t.object_type_id:
        return M.MeasureDefinition(kind="metric", name="all_of_them", title="All of them", object_type_id=t.object_type_id)
    found = M._saved(conn, ws, t.measure or "")
    if found is None:
        raise ActionError(f"There is no metric or rule named {t.measure!r} any more", 404)
    return found[0]


def _known(about: I.Target) -> set[str]:
    """What can be shown. Not a name that a formula and a new column share: it would show another value than was meant."""
    return {p["name"] for p in about.properties} - (about.calculated.problems.keys() if about.calculated else set())


def _check(conn: Connection, ws: str, t: Tile, view: View) -> set[str]:
    """Refuse a tile that cannot work. Returns the properties its objects have."""
    d = _definition(conn, ws, t)
    about = M._check_references(conn, ws, d, view)
    known = _known(about)
    if t.kind == "chart" and not d.group_by:
        raise ActionError(f"{d.title} is one number. A chart needs a metric that is split into groups")
    if t.trend and t.kind != "number":
        raise ActionError("Only a number can show how it moved")
    for p in [*t.columns, *([t.sort] if t.sort else [])]:
        if p not in known:
            raise ActionError(f"{p!r} is not a property of {about.name}")
        if about.hides(view, p):
            raise ActionError(f"{p} is hidden from your role", 403)
    if t.action:
        a = T.action_types.c
        row = conn.execute(sa.select(a.definition).where(a.workspace_id == ws, a.name == t.action, a.status == "active")).first()
        if row is None:
            raise ActionError("That action does not exist", 404)
        if not AX.per_type(conn, ws, AX.ActionDefinition.model_validate(row.definition))[1].keys() & set(about.type_ids):
            raise ActionError(f"That action does not apply to {about.name}")
    return known


# --------------------------------------------------------------------------- what a reader sees
def show(conn: Connection, ws: str, did: str, view: View, chosen: list[Chosen], day: date | None) -> dict:
    """The dashboard with every tile worked out for one reader. A tile that fails says why and the others still show."""
    row = _row(conn, ws, did)
    body = DashboardBody(name=row.name, **row.definition)
    tiles = []
    for t in body.tiles:
        out = {**t.model_dump(mode="json"), "problem": None}
        if t.kind != "note":
            try:
                out |= _work(conn, ws, t, view, chosen, day)
            except ActionError as exc:
                out["problem"] = str(exc)
        tiles.append(out)
    return {"id": row.id, "name": row.name, "version": row.version, "tiles": tiles,
            "filters": [{"property": p, "values": _choices(conn, ws, body, p, view)} for p in body.filters]}


def _narrowed(conn: Connection, ws: str, d: M.MeasureDefinition, view: View, chosen: list[Chosen]
              ) -> tuple[M.MeasureDefinition, list[M.Condition], list[str]]:
    """``d`` with the filters that fit it and all it is worked out from, and the properties of those that do not."""
    every = [d, *(p.d for _, p in _flat(M._formula(conn, ws, d, view)))]
    abouts = [M._check_references(conn, ws, x, view) for x in every]
    fits, not_used = [], []
    for c in chosen:
        if any(a.hides(view, c.property) for a in abouts):
            raise ActionError(f"{c.property} is hidden from your role", 403)
        ok = all(c.property in _known(a) for a in abouts)
        (fits if ok else not_used).append(c)
    only = [c.condition() for c in fits]
    return d.model_copy(update={"conditions": [*d.conditions, *only]}), only, [c.property for c in not_used]


def _flat(f: M._Formula) -> list[tuple[str, M._Formula]]:
    return [x for role, p in f.parts for x in ((role, p), *_flat(p))]


def _work(conn: Connection, ws: str, t: Tile, view: View, chosen: list[Chosen], day: date | None) -> dict:
    plain = _definition(conn, ws, t)
    M._check_references(conn, ws, plain, view)
    d, only, not_used = _narrowed(conn, ws, plain, view, chosen)
    past = None
    if day:
        past = M._History(conn, ws, d, view, M._formula(conn, ws, d, view, only=only))
    out: dict = {"not_filtered_by": not_used, "about": None if t.object_type_id else {
        "name": d.name, "title": d.title, "kind": d.kind, "percent": d.percent, "group_by": d.group_by, "severity": d.severity}}
    if t.kind != "list":
        return {**out, "result": past.on(day) if past and day else M.current(conn, ws, d, view, only=only)}
    if past and day:
        past.on(day)  # says so when nothing is known of that day
    return out | _list(conn, ws, t, d, view, (past.past, day) if past and day and day < T.now().date() else None)


def _list(conn: Connection, ws: str, t: Tile, d: M.MeasureDefinition, view: View, past: tuple | None) -> dict:
    about = M._check_references(conn, ws, d, view)  # again, as a formula may have been edited since
    known = _known(about)
    # A column can be hidden from this reader, or be gone, since the dashboard was made. The rest is still useful.
    may = [p for p in t.columns if p in known and not about.hides(view, p)]
    sort = t.sort if t.sort in known and not about.hides(view, t.sort) else None
    made, today = about.calculated, past[1] if past else T.now().date()
    wanted = [p for p in {*may, *([sort] if sort else [])} if made and p in made.ready]
    found = []
    for o, props in M._matching(conn, ws, d, about, Counter(), past=past):
        if made and wanted:
            props = {**props, **made.values(props, wanted, today)}
        found.append((_order(props.get(sort)) if sort else (), o, props))
    if sort:
        full = sorted((x for x in found if x[0]), key=lambda x: x[0], reverse=t.descending)
        found = [*full, *(x for x in found if not x[0])]  # objects without a value come last either way
    return {"columns": may, "columns_left_out": len(t.columns) - len(may), "total": len(found), "as_of": end_of(today).isoformat() if past else None,
            "objects": [{"id": o.id, "title": o.title, "type_id": o.object_type_id, "values": [props.get(p) for p in may]}
                        for _, o, props in found[:t.rows]]}


def _order(v: Any) -> tuple:
    """Numbers before texts. Empty for an object without a value."""
    if v in (None, ""):
        return ()
    n = _number(v)
    return (0, n, "") if n is not None else (1, 0, str(v).casefold())


def _choices(conn: Connection, ws: str, body: DashboardBody, prop: str, view: View) -> list[Any]:
    """The values to filter by, the most common first. None at all when any type hides the property from this reader."""
    counts: Counter = Counter()
    for tid in {t for x in body.tiles if x.kind != "note" for t in [_about(conn, ws, x)] if t}:
        about = F.target(conn, ws, tid)
        if about is None or about.problem or prop not in _known(about):
            continue
        if about.hides(view, prop):
            return []
        kind = next(p.get("type") for p in about.properties if p["name"] == prop)
        if kind == "boolean":
            return [True, False]
        if about.calculated and prop in about.calculated.ready:
            d = M.MeasureDefinition(kind="metric", name="split", title="Split", object_type_id=tid, group_by=prop)
            try:
                counts.update({g["group"]: g["objects"] for g in M.evaluate(conn, ws, d, view=view)["groups"] if g["group"]})
            except ActionError:  # the formula was edited just now, and uses something hidden
                return []
            continue
        for own, names in about.maps.items():
            if stored := prop if names is None else names.get(prop):
                counts.update({v["value"]: v["count"] for v in values_of(conn, ws, own, stored) if v["value"]})
    return [v for v, _ in counts.most_common(200)]


def _about(conn: Connection, ws: str, t: Tile) -> str | None:
    try:
        return _definition(conn, ws, t).object_type_id
    except ActionError:
        return None


# --------------------------------------------------------------------------- when something it uses changes
def renamed(conn: Connection, ws: str, type_id: str, old: str, new: str) -> list[str]:
    """Follow a property that got a new name. Returns the names of the dashboards that changed."""
    changed = []
    for r in conn.execute(sa.select(D).where(D.c.workspace_id == ws).order_by(D.c.name)).all():
        body = DashboardBody(name=r.name, **r.definition)
        before = body.model_dump()
        still = mine = False
        for t in body.tiles:
            about = None if t.kind == "note" else _about(conn, ws, t)
            if about == type_id:
                mine = True
                t.columns = [new if p == old else p for p in t.columns]
                t.sort = new if t.sort == old else t.sort
            elif about and (x := F.target(conn, ws, about)):
                still = still or old in {p["name"] for p in x.properties}
        if mine and old in body.filters:
            after = [q for p in body.filters for q in ([old, new] if p == old and still else [new] if p == old else [p])]
            body.filters = list(dict.fromkeys(after))[:5]
        if body.model_dump() != before:
            conn.execute(D.update().where(D.c.id == r.id).values(
                definition=body.model_dump(mode="json", include={"tiles", "filters"}), version=r.version + 1))
            changed.append(r.name)
    return changed


def uses(conn: Connection, ws: str) -> list[dict]:
    """Which types each dashboard lists or measures, and the properties its lists show."""
    out = []
    for r in conn.execute(sa.select(D).where(D.c.workspace_id == ws).order_by(D.c.name)):
        body = DashboardBody(name=r.name, **r.definition)
        reads: list[tuple[str, str | None]] = []
        for t in body.tiles:
            if t.kind != "note" and (about := _about(conn, ws, t)):
                reads += [(about, None), *((about, p) for p in (*t.columns, *([t.sort] if t.sort else [])))]
        out.append({"id": r.id, "name": r.name, "reads": reads})
    return out
