"""Dashboards: a page that a team puts together from saved metrics, rules, lists of objects, saved queries, functions and notes.

A dashboard stores what to show and never a number. Each reader gets their own numbers, worked out when they open it,
so a property hidden from them stays hidden here too. A filter, such as one city, narrows every tile whose objects have
that property. A tile that it cannot narrow says so, instead of showing a total that looks filtered.

With several pages, and tiles that follow a record someone chose in a list, a dashboard becomes a small application:
choose a customer, see that customer's invoices and totals, and act on them.

An owner can open one to people who see only some records (``row_limits.py``). They get the same page over their own records. A
tile that cannot be worked out from those alone is left out, because its title could tell of the others.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import actions as AX
from . import asking as ASK
from . import db as T
from . import folders, formats
from . import formulas as F
from . import graphops as G
from . import interfaces as I
from . import labels
from . import linked as L
from . import measures as M
from . import saved_sql as SQ
from .actions import ActionError, Name, PropName, Scalar, _Strict
from .measures import _known, _order
from .past import end_of
from .row_limits import Rows, values_of
from .visibility import View

D = T.dashboards
EVERY_ROW = Rows()
MAX_TILES, MAX_PAGES, MAX_PER_WORKSPACE, MAX_ROWS = 16, 6, 50, 50  # tiles are counted on each page
MAX_QUERIES, SECONDS = 4, 2.0  # on one page, functions included, and for each query


class Tile(_Strict):
    kind: Literal["number", "chart", "list", "note", "record", "query", "function"]
    title: str = Field(default="", max_length=120)
    width: Literal[1, 2, 3] = 1  # of the three columns of the page
    measure: Name | None = None  # of a number, a chart, or a list of the objects behind it
    trend: bool = False
    object_type_id: str | None = Field(default=None, max_length=40)  # a list of every object of one type, or the chosen one
    columns: list[PropName] = Field(default_factory=list, max_length=8)
    sort: PropName | None = None
    descending: bool = False
    rows: int = Field(default=10, ge=1, le=MAX_ROWS)
    action: Name | None = None  # offered next to each object of a list
    text: str = Field(default="", max_length=2000)
    page: int = Field(default=0, ge=0, lt=MAX_PAGES)
    follows: str | None = Field(default=None, max_length=40)  # only objects linked to the chosen one of this type
    link: str | None = Field(default=None, max_length=40)  # by this link type, when several lead there
    then: str | None = Field(default=None, max_length=40)  # and by this one from there, when the chosen one is two links away
    opens: int | None = Field(default=None, ge=0, lt=MAX_PAGES)  # the page to go to when one of a list is chosen
    query: str | None = Field(default=None, max_length=40)  # the id of a saved query
    function: Name | None = None  # one in code, which answers with a value or with records
    inputs: dict[str, Scalar] = Field(default_factory=dict, max_length=SQ.MAX_INPUTS)  # values for either, instead of a query's own first ones
    takes: str | None = Field(default=None, max_length=80)  # the input that gets the chosen record, for a query its _id

    @model_validator(mode="after")
    def _shape(self) -> Tile:
        if self.kind == "note":
            if not self.text.strip():
                raise ValueError("write something in the note")
        elif self.kind == "record":
            if self.object_type_id is None or self.measure is not None:
                raise ValueError("choose the type of the record to show")
        elif self.kind in ("query", "function"):
            if getattr(self, self.kind) is None or self.measure is not None or self.object_type_id is not None:
                raise ValueError("choose a saved query" if self.kind == "query" else "choose a function")
            if (self.follows is None) != (self.takes is None) or self.link:
                raise ValueError("say which input gets the chosen record, and of which type it is")
        elif self.kind == "list":
            if (self.measure is None) == (self.object_type_id is None):
                raise ValueError("a list shows the objects of one type, or of one metric or rule")
        elif self.measure is None:
            raise ValueError("choose a metric or rule")
        if self.query and self.kind != "query" or self.function and self.kind != "function" or (
                self.kind not in ("query", "function") and (self.inputs or self.takes)):
            raise ValueError("only a tile with a saved query or a function has inputs")
        if self.follows and self.kind in ("note", "record"):
            raise ValueError("only numbers, bars, lists, queries and functions can follow a chosen record")
        if self.link and not self.follows:
            raise ValueError("a link needs a record to follow")
        if self.then and not self.link:
            raise ValueError("say which link leads to the records in between")
        if self.opens is not None and self.kind != "list":
            raise ValueError("only a list can open a page")
        return self

    @property
    def needs(self) -> str | None:
        """The type of the record that has to be chosen first."""
        return self.object_type_id if self.kind == "record" else self.follows


class DashboardBody(_Strict):
    name: str = Field(min_length=1, max_length=80)
    tiles: list[Tile] = Field(max_length=MAX_TILES * MAX_PAGES)
    pages: list[str] = Field(default_factory=list, max_length=MAX_PAGES)  # their names; none for a single page
    filters: list[PropName] = Field(default_factory=list, max_length=5)  # properties to choose a value of
    version: int | None = None  # the one this edit started from
    for_limited: bool = False  # also for people who see only some records. Only an owner decides that

    @model_validator(mode="after")
    def _shape(self) -> DashboardBody:
        self.name = self.name.strip()
        if not self.name:
            raise ValueError("give the dashboard a name")
        if len(set(self.filters)) < len(self.filters):
            raise ValueError("a filter is listed twice")
        self.pages = [p.strip() for p in self.pages]
        if any(not 1 <= len(p) <= 40 for p in self.pages):
            raise ValueError("give each page a name of up to 40 letters")
        if len({p.casefold() for p in self.pages}) < len(self.pages):
            raise ValueError("two pages have the same name")
        if any(max(t.page, t.opens or 0) >= max(1, len(self.pages)) for t in self.tiles):
            raise ValueError("a tile is on, or opens, a page that is not there")
        if max(Counter(t.page for t in self.tiles).values(), default=0) > MAX_TILES:
            raise ValueError(f"a page can have {MAX_TILES} tiles")
        if max(Counter(t.page for t in self.tiles if t.kind in ("query", "function")).values(), default=0) > MAX_QUERIES:
            raise ValueError(f"a page can have {MAX_QUERIES} tiles with a saved query or a function")
        return self

    def stored(self) -> dict:
        """As saved. Without the newer parts it stays readable for a DataGram from before they existed."""
        out = self.model_dump(mode="json", include={"tiles", "filters", "pages"})
        if not self.pages:
            del out["pages"]
        if self.for_limited:
            out["for_limited"] = True
        for t in out["tiles"]:
            for k in ("page", "follows", "link", "then", "opens", "query", "function", "inputs", "takes"):
                if t[k] is None or (k in ("page", "inputs") and not t[k]):
                    del t[k]
        return out


class Chosen(_Strict):
    property: PropName
    value: Scalar | None  # None stands for objects without a value

    def condition(self) -> M.Condition:
        return M.Condition(property=self.property, op="is_empty") if self.value is None else \
            M.Condition(property=self.property, op="eq", value=self.value)


# --------------------------------------------------------------------------- saved dashboards
def listed(conn: Connection, ws: str, view: View, user_id: str, role: str, rows: Rows = EVERY_ROW) -> list[dict]:
    at, rights = folders.boards(conn, ws), folders.Rights(conn, ws, user_id, role)
    return [{"id": r.id, "name": r.name, "folder_id": None if rows.limited else at.get(r.id), "may_change": not rows.limited and rights.may(at.get(r.id))} for r in conn.execute(
        sa.select(D.c.id, D.c.name, D.c.definition).where(D.c.workspace_id == ws).order_by(sa.func.lower(D.c.name), D.c.id))
        if r.id not in view.boards and (not rows.limited or r.definition.get("for_limited"))]


def _row(conn: Connection, ws: str, did: str, change: bool = False, view: View | None = None) -> Any:
    q = sa.select(D).where(D.c.workspace_id == ws, D.c.id == did)
    row = conn.execute(q.with_for_update() if change else q).first()
    if row is None or view is not None and did in view.boards:
        raise ActionError("Dashboard not found", 404)
    return row


def _hold(conn: Connection, ws: str, did: str | None, folder: str | None, view: View, user_id: str, role: str) -> None:
    """Refuse somebody who may not change what is in the folder of this dashboard, or in the one where it is made."""
    at = folder
    if did:
        _row(conn, ws, did, change=True, view=view)  # held first: whoever moves it is done by then, and where it is now counts
        if did in labels.closed_boards(conn, ws, user_id, role):
            raise ActionError("Dashboard not found", 404)
        at = folders.boards(conn, ws).get(did)
    elif folder:
        try:
            folders.stays(conn, ws, folder)
        except LookupError as exc:
            raise ActionError(str(exc), 404) from exc
    if not folders.may(conn, ws, at, user_id, role):
        raise ActionError(folders.NOT_YOURS if at else "This needs the editor role", 403)


def move(conn: Connection, ws: str, did: str, folder: str | None, view: View, user_id: str, role: str) -> tuple[str, set[str]]:
    """Put a dashboard in a folder, or in none. Returns its name, and the labels that came or went."""
    folders.in_turn(conn, ws)
    name = _row(conn, ws, did, change=True, view=view).name  # it is not deleted meanwhile
    return name, folders.put_in(conn, ws, T.folder_boards, did, folder, user_id, role)


def save(conn: Connection, ws: str, did: str | None, body: DashboardBody, view: View, user: dict, role: str = "editor", folder: str | None = None) -> str:
    """``folder`` is where a new one is made. ``move`` puts it elsewhere later."""
    owner = role == "owner"
    _hold(conn, ws, did, folder, view, user["id"], role)
    if folder and not did and labels.shuts(conn, ws, folder, user["id"], role):
        raise ActionError("A security label covers that folder, and you do not hold it", 403)
    if not owner and (body.for_limited or did and _row(conn, ws, did, change=True).definition.get("for_limited")):
        raise ActionError("People who see only some records can open this dashboard, so only an owner can change it", 403)
    have = conn.execute(sa.select(D.c.id, D.c.name).where(D.c.workspace_id == ws)).all()
    if any(r.id != did and r.name.casefold() == body.name.casefold() for r in have):
        raise ActionError(f"There is already a dashboard called {body.name}", 409)
    if did and view.actions and view.actions & {t.get("action") for t in _row(conn, ws, did).definition["tiles"]}:
        raise ActionError("This dashboard offers an action that a security label keeps from you, and saving it would take that away", 403)
    known: set[str] = set()
    for t in body.tiles:
        if t.kind != "note":
            known |= _check(conn, ws, t, view)
    _can_choose(conn, ws, body)
    if lost := [p for p in body.filters if p not in known]:
        raise ActionError(f"No tile is about objects with a property {lost[0]!r}")
    values = {"name": body.name, "definition": body.stored(),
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
    if folder:
        conn.execute(T.folder_boards.insert().values(dashboard_id=did, folder_id=folder))
    return did


def delete(conn: Connection, ws: str, did: str, view: View, user_id: str, role: str = "editor") -> str:
    _hold(conn, ws, did, None, view, user_id, role)
    row = _row(conn, ws, did, change=True)
    if role != "owner" and row.definition.get("for_limited"):
        raise ActionError("People who see only some records can open this dashboard, so only an owner can delete it", 403)
    conn.execute(T.folder_boards.delete().where(T.folder_boards.c.dashboard_id == did))
    conn.execute(D.delete().where(D.c.id == did))
    return row.name


def _definition(conn: Connection, ws: str, t: Tile, view: View | None = None) -> M.MeasureDefinition:
    """The metric or rule behind a tile, unless a label keeps it from ``view``. A list of a whole type is a count of it."""
    if view is not None and t.measure in view.measures:
        raise ActionError(M.KEPT, 403)
    if t.object_type_id:
        return M.MeasureDefinition(kind="metric", name="all_of_them", title="All of them", object_type_id=t.object_type_id)
    found = M._saved(conn, ws, t.measure or "")
    if found is None:
        raise ActionError(f"There is no metric or rule named {t.measure!r} any more", 404)
    return found[0]


def _can_choose(conn: Connection, ws: str, body: DashboardBody) -> None:
    """Refuse a tile that waits for a record nobody can choose."""
    offered: set[str] = set()
    for t in body.tiles:
        if t.kind == "list" and (about := F.target(conn, ws, _definition(conn, ws, t).object_type_id)):
            offered |= {i for i in about.type_ids if i != t.follows}
    for t in body.tiles:
        if t.needs and t.needs not in offered:
            about = F.target(conn, ws, t.needs)
            raise ActionError(f"Add a list of {about.name if about else 'those records'} to choose one from")


def _followed(conn: Connection, ws: str, tid: str) -> I.Target:
    about = F.target(conn, ws, tid)
    if about is None or about.is_interface:
        raise ActionError("A chosen record has to be of one object type", 404 if about is None else 422)
    return about


def _ways(conn: Connection, ws: str, t: Tile, d: M.MeasureDefinition) -> tuple[M.Way, ...]:
    """The links that lead from the objects ``d`` is about to the record that ``t`` follows."""
    chosen, about = _followed(conn, ws, t.follows or ""), F.target(conn, ws, d.object_type_id)
    if about is None:
        raise ActionError("Object type not found", 404)
    types, links = G._type_map(conn, ws), list(G._link_type_map(conn, ws).values())
    out: list[M.Way] = []
    for tid in about.type_ids:
        if t.then:
            out += [((e.link_type_id, e.own), (f.link_type_id, f.own)) for e in L.ends(types, links, tid) if e.link_type_id == t.link
                    for f in L.ends(types, links, e.type_id) if f.link_type_id == t.then and f.type_id == chosen.id]
            continue
        every = [e for e in L.ends(types, links, tid) if e.type_id == chosen.id]
        named = [e for e in every if e.link_type_id == t.link]
        if len(every) > 1 and not named:
            raise ActionError(f"There are several links from {about.name} to {chosen.name}. Choose one: {', '.join(e.link for e in every)}")
        out += [((e.link_type_id, e.own),) for e in named or every]
    if not out:
        raise ActionError(f"{d.title}: {about.name} has no link{'s that lead' if t.then else ''} to {chosen.name}")
    return tuple(out)


def _check(conn: Connection, ws: str, t: Tile, view: View) -> set[str]:
    """Refuse a tile that cannot work. Returns the properties its objects have."""
    if t.kind == "query":
        if t.follows:
            _followed(conn, ws, t.follows)
        asks = [SQ.Input(**i) for i in SQ.found(conn, ws, view, t.query or "")["inputs"]]
        if t.takes and not any(i.name == t.takes and i.type == "text" for i in asks):
            raise ActionError(f"The query has no input {t.takes} for text, which the chosen record needs")
        SQ.values(asks, t.inputs | ({t.takes: "obj_1"} if t.takes else {}))
        return set()
    if t.kind == "function":
        ASK.check(conn, ws, t.function or "", t.inputs, t.takes, _followed(conn, ws, t.follows).name if t.follows else None)
        return set()
    d = _definition(conn, ws, t, view)
    about = M._check_references(conn, ws, d, view)
    known = _known(about)
    if t.needs:
        _followed(conn, ws, t.needs)
    if t.follows:
        for x in [d, *(p.d for _, p in _flat(M._formula(conn, ws, d, view)))]:
            _ways(conn, ws, t, x)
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
        if row is None or t.action in view.actions:
            raise ActionError("That action does not exist", 404)
        if not AX.per_type(conn, ws, AX.ActionDefinition.model_validate(row.definition))[1].keys() & set(about.type_ids):
            raise ActionError(f"That action does not apply to {about.name}")
    return known


# --------------------------------------------------------------------------- what a reader sees
def show(conn: Connection, ws: str, did: str, view: View, chosen: list[Chosen], day: date | None,
         page: int = 0, of: dict[str, str] | None = None, rows: Rows = EVERY_ROW) -> dict:
    """One page of the dashboard, worked out for one reader. A tile that fails says why and the others still show.

    ``of`` holds the records that were chosen, by type."""
    row = _row(conn, ws, did, view=view)
    body = DashboardBody(name=row.name, **row.definition)
    page = page if page < len(body.pages) else 0
    left_out = 0
    if rows.limited:
        if not body.for_limited:
            raise ActionError("Dashboard not found", 404)
        if day and day != T.now().date():  # what they see is decided by the values now
            raise ActionError("You see part of this workspace, and that is known for today only", 403)
        day = None  # the way that reads a day back knows nothing of whose records these are
        some = [t for t in body.tiles if _fits(conn, ws, t, rows)]
        left_out = sum(t.page == page for t in body.tiles) - sum(t.page == page for t in some)
        body.tiles = [t.model_copy(update={"action": None, "trend": False}) for t in some]
    theirs = rows.among(conn, ws, set((of or {}).values()))
    records = {tid: _chosen(conn, ws, tid, oid) for tid, oid in (of or {}).items() if tid in {t.needs for t in body.tiles} and oid in theirs}
    # The query of a tile and what fills it in are told only to who may run it. Gone and hidden look the same.
    told = {s["id"] for s in SQ.listed(conn, ws, view, editor=False)} if view and any(t.query for t in body.tiles) else None
    tiles = []
    for t in body.tiles:
        if rows.limited and t.page != page:  # it was not worked out, so nobody knows yet whether it may be shown
            continue
        out = {**t.model_dump(mode="json"), "problem": None}
        if t.query and told is not None and t.query not in told:
            out |= {"query": None, "inputs": {}, "takes": None}
        if t.measure in view.measures:
            out["measure"] = None
        if t.action in view.actions:
            out["action"] = None
        if t.kind != "note" and t.page == page:
            try:
                record = records.get(t.needs or "")
                if t.needs and record is None:
                    if rows.limited:  # what it is worked out from can reach beyond their records, and then they do not hear of it
                        _work(conn, ws, t, view, chosen, None, None, rows)
                    out["waits_for"] = _followed(conn, ws, t.needs).name
                elif t.kind == "query":
                    out |= _answer(conn, ws, t, view, chosen, day, record["id"] if record else None)
                elif t.kind == "function":
                    out |= _asked(conn, ws, t, view, chosen, day, record["id"] if record else None)
                else:
                    out |= _work(conn, ws, t, view, chosen, day, record["id"] if record else None, rows)
            except ActionError as exc:
                if rows.limited:
                    left_out += 1
                    continue
                out["problem"] = str(exc)
        tiles.append(out)
    return {"id": row.id, "name": row.name, "version": row.version, "tiles": tiles, "pages": body.pages, "page": page,
            "to_choose": sorted({t.needs for t in body.tiles if t.needs}), "chosen": [r for r in records.values() if r],
            "filters": [{"property": p, "values": found} for p in body.filters if (found := _choices(conn, ws, body, p, view, rows)) or not rows.limited],
            "for_limited": body.for_limited, "left_out": left_out}


def _fits(conn: Connection, ws: str, t: Tile, rows: Rows) -> bool:
    """If a tile is about records that someone sees, and is not worked out from others. What only shows then is caught by ``_work``."""
    if t.kind == "note":
        return True
    if t.kind in ("query", "function") or t.then or t.needs and t.needs not in rows.types:  # the record in between may not be theirs
        return False
    tid = _about(conn, ws, t)
    about = F.target(conn, ws, tid) if tid else None
    return about is not None and set(about.type_ids) <= rows.types


def _answer(conn: Connection, ws: str, t: Tile, view: View, chosen: list[Chosen], day: date | None, record: str | None) -> dict:
    if day and day < T.now().date():
        raise ActionError("A saved query reads the objects as they are now, and not on a past day")
    try:
        question = SQ.question(conn, ws, view, t.query or "", t.inputs | ({t.takes: record} if t.takes and record else {}), seconds=SECONDS)
    except ActionError as exc:
        if exc.status == 404:  # said in the same way for both, as a hidden property is not told
            raise ActionError("The saved query of this tile is not there any more, or it uses something that you may not see", 404) from exc
        raise
    with question:
        return {"asked": question.name, "answer": question.answer(t.rows, 100_000), "not_filtered_by": [c.property for c in chosen]}


def _asked(conn: Connection, ws: str, t: Tile, view: View, chosen: list[Chosen], day: date | None, record: str | None) -> dict:
    if day and day < T.now().date():
        raise ActionError("A function reads the records as they are now, and not on a past day")
    said = ASK.ask(conn, ws, t.function or "", t.inputs | ({t.takes: record} if t.takes and record else {}), view)
    records = said["records"]
    return {"asked": said["use"], "said": {**said, "records": records and records[:t.rows], "total": len(records or ())},
            "not_filtered_by": [c.property for c in chosen]}


def _chosen(conn: Connection, ws: str, tid: str, oid: str) -> dict | None:
    """The record, unless it is gone or of another type: then the page asks for one again."""
    o = T.objects.c
    r = conn.execute(sa.select(o.id, o.title).where(o.workspace_id == ws, o.id == oid, o.object_type_id == tid, o.status == "active")).first()
    return {"id": r.id, "title": r.title, "type_id": tid, "type": _followed(conn, ws, tid).name} if r else None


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


def _work(conn: Connection, ws: str, t: Tile, view: View, chosen: list[Chosen], day: date | None,
          record: str | None, rows: Rows = EVERY_ROW) -> dict:
    plain = _definition(conn, ws, t, view)
    M._check_references(conn, ws, plain, view)
    d, only, not_used = _narrowed(conn, ws, plain, view, [] if t.kind == "record" else chosen)
    def of(x: M.MeasureDefinition) -> M.Of:
        return M.Of(record or "", _ways(conn, ws, t, x) if t.follows else ())
    past = None
    if day:
        past = M._History(conn, ws, d, view, M._formula(conn, ws, d, view, only=only, of=of if record else None), also=[*t.columns, *([t.sort] if t.sort else [])], listed=t.kind in ("list", "record"))
    out: dict = {"not_filtered_by": not_used, "about": None if t.object_type_id else {
        "name": d.name, "title": d.title, "kind": d.kind, "percent": d.percent, "group_by": d.group_by, "group_every": d.group_every, "group_bands": d.group_bands, "group_width": d.group_width, "then_by": d.then_by, "severity": d.severity,
        "object_type_id": d.object_type_id, **({"format": fmt} if (fmt := formats.of_measure(d, formats.listed(conn, ws, view))) else {})}}
    if t.kind not in ("list", "record"):
        result = past.on(day) if past and day else M.current(conn, ws, d, view, only=only, of=of if record else None, seen=rows)
        return {**out, "result": M.for_limited(result) if rows.limited else result}
    if past and day:
        past.on(day)  # says so when nothing is known of that day
    return out | _list(conn, ws, t, d, view, (past.past, day) if past and day and day < T.now().date() else None, of(d) if record else None, rows)


def _list(conn: Connection, ws: str, t: Tile, d: M.MeasureDefinition, view: View, past: tuple | None, of: M.Of | None,
          rows: Rows = EVERY_ROW) -> dict:
    about = M._check_references(conn, ws, d, view)  # again, as a formula may have been edited since
    known = _known(about)
    if rows.limited:
        if any(c.link_type_id or c.by_list() for c in d.conditions):  # as for a number: they can lead to records that are not theirs
            raise ActionError("It looks beyond their records")
        if about.calculated:
            known -= {p for p in (*t.columns, t.sort or "") if about.calculated.linked_of([p])}
    # A column can be hidden from this reader, or be gone, since the dashboard was made. The rest is still useful.
    may = [p for p in t.columns if p in known and not about.hides(view, p)]
    sort = t.sort if t.sort in known and not about.hides(view, t.sort) else None
    today = past[1] if past else T.now().date()
    found = []
    for o, props in M._matching(conn, ws, d, about, Counter(), past=past, also=[*may, *([sort] if sort else [])], of=of, seen=rows):
        found.append((_order(props.get(sort)) if sort else (), o, props))
    if sort:
        full = sorted((x for x in found if x[0]), key=lambda x: x[0], reverse=t.descending)
        found = [*full, *(x for x in found if not x[0])]  # objects without a value come last either way
    return {"of_type": about.name, "columns": may, "columns_left_out": len(t.columns) - len(may), "total": len(found), "as_of": end_of(today).isoformat() if past else None,
            "objects": [{"id": o.id, "title": o.title, "type_id": o.object_type_id, "values": [props.get(p) for p in may]}
                        for _, o, props in found[:t.rows]]}


def _choices(conn: Connection, ws: str, body: DashboardBody, prop: str, view: View, rows: Rows = EVERY_ROW) -> list[Any]:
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
            if rows.limited and about.calculated.linked_of([prop]):
                continue
            d = M.MeasureDefinition(kind="metric", name="split", title="Split", object_type_id=tid, group_by=prop)
            try:
                counts.update({g["group"]: g["objects"] for g in M.evaluate(conn, ws, d, view=view, seen=rows)["groups"] if g["group"]})
            except ActionError:  # the formula was edited just now, and uses something hidden
                return []
            continue
        for own, names in about.maps.items():
            if stored := prop if names is None else names.get(prop):
                counts.update({v["value"]: v["count"] for v in values_of(conn, ws, own, stored, rows) if v["value"]})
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
                definition=body.stored(), version=r.version + 1))
            changed.append(r.name)
    return changed


def followed(t: Tile, links: dict[str, dict]) -> set[str]:
    """The type a tile follows, and the one in between when that is two links away."""
    last = links.get(t.then or "")
    return {x for x in (t.follows, *((last["source_type_id"], last["target_type_id"]) if last else ())) if x}


def uses(conn: Connection, ws: str) -> list[dict]:
    """Which types each dashboard lists or measures, and the properties its lists show."""
    out, links = [], G._link_type_map(conn, ws)
    for r in conn.execute(sa.select(D).where(D.c.workspace_id == ws).order_by(D.c.name)):
        body = DashboardBody(name=r.name, **r.definition)
        reads: list[tuple[str, str | None]] = []
        for t in body.tiles:
            if t.kind != "note" and (about := _about(conn, ws, t)):
                reads += [(x, None) for x in followed(t, links)]
                reads += [(about, None), *((about, p) for p in (*t.columns, *([t.sort] if t.sort else [])))]
        out.append({"id": r.id, "name": r.name, "reads": reads, "functions": {t.function for t in body.tiles if t.function}})
    return out
