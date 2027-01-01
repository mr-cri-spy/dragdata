"""What a program of a customer's own can ask over HTTPS, with the same token as an agent, and what its library is made from.

``/api/dg/v1`` reads records, follows links, adds up, asks functions and metrics, and asks for actions. The clients that
``library.py`` writes call it, and so can anything else that speaks HTTP.

* **Nothing new is decided here.** The token chooses the workspace and its scopes, as for an agent. Conditions, links and
  sums are those of Explore and the metrics. A hidden property is refused like one that is not there.
* **An action is only asked for.** It waits until a person approves it. With ``check_only`` nothing is kept at all.
* **A token can be for chosen parts only**: some types, actions, functions and metrics. What is not among them is refused in
  the same words as what does not exist. A chosen metric, function, action or calculated property still works as its
  owner made it, also where it reads other types: picking it is saying that its result may be known.
* **A page where people sign in** (``own_pages.py``) asks here too. Then the chosen parts are the most it gets, and of them
  only what that person may see: their properties, their records, their labels. An action is run as them, with their role.
* **For a token, where a label closes a whole kind of record, everything here is closed.** A sum could
  tell of records that nobody may name to a program.
* **A long list is read in parts.** Without a sort order each part starts after the last id of the one before, so the
  hundredth part costs as much as the first. Records that change in between are read as they are then.
"""
from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse
from collections import Counter
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, nullcontext
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, Response
from pydantic import Field, ValidationError, model_validator
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from . import actions as AX
from . import ask_model
from . import asking as ASK
from . import attached
from . import code_functions as CF
from . import db as T
from . import detailed_links as DL
from . import explore as E
from . import formulas as F
from . import graphops as G
from . import interfaces as I
from . import labels, library, lists, splits
from . import linked as L
from . import measures as M
from . import outside
from . import own_pages as OP
from . import worked_out as WO
from .actions import ActionError, PropName, _number, _Strict
from .agent_access import Chosen, authenticate, reach_of
from .auth import ROLES, require_csrf, require_role, user_from_request
from .pipeline import jsonable
from .row_limits import CLOSED as NOT_FOR_LIMITED
from .row_limits import Rows
from .runtime import Runtime
from .storage import StorageError
from .visibility import EVERYTHING, View, guard

MAX_PAGE, MAX_IDS, MAX_SETS = 1000, 1000, 20
MAX_LISTS = 20  # that one question watches
PART, PARTS = 500, 40  # so many records are looked at together, and so many times for one answer
MAX_FILES = 100  # that somebody sent and no action holds yet
ONLY_READS = "This token can only read. Ask a workspace owner for one that may propose changes"
CLOSED = "A security label closes a kind of record in this workspace, so programs get nothing here"
Id = Annotated[str, Field(min_length=1, max_length=40)]


class Set(_Strict):
    """Some records: those of a type that meet conditions, or what they are linked to, step by step."""
    steps: list[E.Step] = Field(min_length=1, max_length=E.MAX_STEPS)
    ids: list[Id] | None = Field(default=None, max_length=MAX_IDS)  # the first step finds only these
    among: Joined | None = None  # and only those that are in this
    worked_out: list[WO.WorkedOut] = Field(default_factory=list, max_length=WO.MOST)  # values that only this question knows

    @model_validator(mode="after")
    def _shape(self) -> Set:
        if self.steps[0].link or any(s.link is None for s in self.steps[1:]):
            raise ValueError("every step after the first one needs the link that leads to it")
        if self.among and any(s.steps[-1].object_type_id != self.steps[0].object_type_id for s in self.among.sets):
            raise ValueError("only sets of records of one type can be joined")
        if len([*self.every()]) > MAX_SETS + 1:
            raise ValueError(f"at most {MAX_SETS} sets can be joined for one answer")
        return self

    def every(self) -> Iterator[Set]:
        """This one and all that it is joined from."""
        yield self
        for s in self.among.sets if self.among else ():
            yield from s.every()


class Joined(_Strict):
    """Records that are in any of some sets, in all of them, or in the first and none of the others."""
    op: Literal["union", "intersect", "subtract"]
    sets: list[Set] = Field(min_length=2, max_length=MAX_SETS)


Set.model_rebuild()


class Columns(Set):
    columns: list[PropName] | None = Field(default=None, max_length=300)  # None: every property
    sort: PropName | None = None
    descending: bool = False


class Page(Columns):
    after: str | None = Field(default=None, max_length=40)  # ``next`` of the page before
    size: int = Field(default=100, ge=1, le=MAX_PAGE)
    fixed: bool = False  # all pages as the list is when the first one is asked for


class Followed(Columns):
    seen: str | None = Field(default=None, max_length=40)  # ``mark`` of the answer before


class Watch(Followed):
    wait: int = Field(default=0, ge=0, le=25)  # seconds that the answer may take if there is nothing new yet


class WatchMany(_Strict):
    lists: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_LISTS)  # each a ``Followed``, looked at one by one, so that a wrong one spoils no other
    wait: int = Field(default=0, ge=0, le=25)


class Sum(Set):
    aggregate: Literal["count", "sum", "avg", "min", "max", "count_distinct", "percentile"] = "count"
    percentile: int | None = Field(default=None, ge=1, le=99)
    property: PropName | None = None
    times: PropName | None = None
    group_by: PropName | None = None
    group_every: splits.Every | None = None
    year_starts: int | None = Field(default=None, ge=1, le=12)
    group_bands: list[Annotated[int | float, Field(allow_inf_nan=False)]] = Field(default_factory=list, max_length=splits.MAX_BANDS)
    group_width: Annotated[int | float, Field(gt=0, allow_inf_nan=False)] | None = None
    then_by: PropName | None = None


class Input(_Strict):
    object_id: Id | None = None
    parameters: dict[str, Any] = Field(default_factory=dict, max_length=50)
    why: str = Field(min_length=10, max_length=500)  # read by the person who decides
    key: str | None = Field(default=None, min_length=8, max_length=80, pattern=r"^[\w.-]+$")  # the same key never asks twice


class Asked(Input):
    check_only: bool = False


class OneOf(Input):
    action: str = Field(min_length=1, max_length=120)


class Together(_Strict):
    """Actions that are all asked for, or none of them."""
    asks: list[OneOf] = Field(min_length=1, max_length=20)
    check_only: bool = False


# --------------------------------------------------------------------------- what a token opens
def _allow(only: Chosen | None, part: Literal["actions", "functions", "metrics"], name: str) -> None:
    if only is not None and name not in getattr(only, part):
        raise ActionError(f"This token opens no {part[:-1]} {name!r}", 403)


def _links(types: dict, links: dict, ways: list[DL.Way], type_id: str, there: set[str]) -> list[dict]:
    """The links of a type of which every end, and the records in between, are among these types."""
    return sorted([{"id": e.link_type_id, "name": e.link, "type_id": e.type_id, "back": False} for e in L.ends(types, links.values(), type_id) if e.type_id in there]
                  + [{"id": w.id, "name": w.name, "type_id": w.to_type, "back": w.back} for w in ways
                     if w.from_type == type_id and w.to_type in there and w.through in there],
                  key=lambda x: (x["name"].casefold(), x["id"], x["type_id"], x["back"]))


def _within(conn: Connection, ws: str, q: Set, only: Chosen | None) -> None:
    """Refuse a question that touches a type which the token does not open, also one that only counts links to it."""
    if only is None:
        return
    for one in q.among.sets if q.among else ():
        _within(conn, ws, one, only)
    there = set(only.types)
    abouts = {i: I.target(conn, ws, i) for i in {s.object_type_id for s in q.steps}}
    own = {i: about.type_ids if about else [i] for i, about in abouts.items()}  # an interface is about several
    if any(not set(ids) <= there for ids in own.values()):
        raise ActionError("This token does not open that type", 403)
    types, links, ways = G._type_map(conn, ws), G._link_type_map(conn, ws), DL.ways(conn, ws)
    may = {i: {x["id"] for x in _links(types, links, ways, i, there)} for ids in own.values() for i in ids}
    used = [(i, way.link_type_id) for s in q.steps for c in s.conditions if c.link_type_id and (about := abouts[s.object_type_id])
            for i in own[s.object_type_id] if (way := about.way(i, c.link_type_id))]
    # A shared link of an interface leads from types that are open to one that is open, and nothing is in between.
    used += [(before.object_type_id, s.link) for before, s in zip(q.steps, q.steps[1:]) if s.link and not abouts[before.object_type_id]]
    if any(link not in may.get(i, ()) for i, link in used) or any(c.link_type_id for s in q.steps for c in s.details):
        raise ActionError("This token does not open that link", 403)


def check_chosen(conn: Connection, ws: str, only: Chosen, propose: bool, view: View | None = None) -> None:
    """Before a token is made: everything it names is there, and what it names fits together."""
    what = describe(conn, ws, view=view)
    for part, key in (("types", "id"), ("actions", "name"), ("functions", "name"), ("metrics", "name")):
        if odd := set(getattr(only, part)) - {x[key] for x in what[part]}:
            raise HTTPException(422, f"There is no {part[:-1]} {min(odd)!r} that a program could use")
    if only.actions and not propose:
        raise HTTPException(422, "A token for actions has to be one that may propose changes")
    kept = {x["name"] for x in library.usable(limited(what, only))}
    if odd := set(only.functions) - kept:
        raise HTTPException(422, f"The function {min(odd)!r} takes or gives records of a type that is not chosen. Choose that type too")
    for a in what["actions"]:
        if a["name"] in only.actions and a["needs_object"] and not set(a["applies_to"]) & set(only.types):
            raise HTTPException(422, f"The action {a['name']!r} is about a type that is not chosen. Choose that type too")


def limited(what: dict, only: Chosen) -> dict:
    """What ``describe`` says, without the parts that are not chosen."""
    there = set(only.types)
    shapes = [i for i in what["interfaces"] if set(i["types"]) <= there]
    there |= {i["id"] for i in shapes}
    shapes = [{**i, "links": [x for x in i["links"] if x["type_id"] in there]} for i in shapes]
    return {**what, "types": [t for t in what["types"] if t["id"] in there], "interfaces": shapes, "functions": [f for f in what["functions"] if f["name"] in only.functions],
            "metrics": [m for m in what["metrics"] if m["name"] in only.metrics],
            "actions": [{**a, "applies_to": [i for i in a["applies_to"] if i in there]} for a in what["actions"] if a["name"] in only.actions]}


def _eyes(conn: Connection, g: dict) -> tuple[View, Rows]:
    """What may be seen: by the person who signed in to a page, or by an agent."""
    ws, user = g["workspace_id"], g.get("user")
    if user is None:
        return View.load(conn, ws), E.EVERY_ROW  # ``grant`` refuses it where a label closes a kind of record
    return View.load(conn, ws, g["role"], user["id"]), Rows.load(conn, ws, user["id"], g["role"])


@contextmanager
def asked(conn: Connection, g: dict, q: Set) -> Iterator[tuple[View, Rows]]:
    """Who asks may ask this, and inside the values are known that the question works out for itself."""
    _within(conn, g["workspace_id"], q, g["only"])
    view, rows = _eyes(conn, g)
    with WO.using(conn, g["workspace_id"], q, view, g["only"], tell_hidden="user" in g):
        yield view, rows


# --------------------------------------------------------------------------- reading
def _only_theirs(q: Set, rows: Rows) -> None:
    for s in q.every():
        E._only_theirs(E.Exploration.model_construct(steps=s.steps, against=None), rows)


def _joined(conn: Connection, ws: str, j: Joined, view: View, rows: Rows) -> set[str]:
    out: set[str] | None = None
    for s in j.sets:
        found = {o.id for o, _ in E._walk(conn, ws, s.steps, view, rows, start=_start(conn, ws, s, view, rows))[1]}
        out = found if out is None else out | found if j.op == "union" else out & found if j.op == "intersect" else out - found
    return out or set()


def _start(conn: Connection, ws: str, q: Set, view: View, rows: Rows) -> set[str] | None:
    """Which objects the first step may find, or None if any."""
    given = None if q.ids is None else set(q.ids)
    if q.among is None:
        return given
    joined = _joined(conn, ws, q.among, view, rows)
    return joined if given is None else joined & given


def onward(conn: Connection, ws: str, q: Set, view: View, rows: Rows) -> set[str] | None:
    """Which objects the last step may find, or None if any."""
    start = _start(conn, ws, q, view, rows)
    if len(q.steps) == 1:
        return start
    before, last = q.steps[:-1], q.steps[-1]
    _, found, _, _ = E._walk(conn, ws, before, view, rows, start=start)
    _, about = E._about(conn, ws, last, view)
    return E.onward(conn, ws, last, before[-1].object_type_id, about, {o.id for o, _ in found}, view, rows)[0]


def said(kind: str | None, v: Any) -> Any:
    """A value as its property says it is: a number with a decimal point as text, so that no digit is lost on the way, and
    a day as 2026-12-29. Raises ``ValueError`` for one that is something else."""
    if v in (None, "", []):
        return None
    if kind and lists.fields(kind) and isinstance(v, dict):
        return {k: said(lists.fields(kind).get(k), x) for k, x in v.items()}
    if one := lists.element(kind):
        return [said(one, x) for x in lists.each(v)]
    if kind == "integer":
        n = _number(v)
        if n is None or n != n.to_integral_value():
            raise ValueError(v)
        return int(n)
    if kind in E.NUMERIC:
        if (n := _number(v)) is None:
            raise ValueError(v)
        return format(n, "f")
    if kind == "date":
        if (day := F._typed(F.DATE, v)) is None:
            raise ValueError(v)
        return day.isoformat()
    if kind == "datetime":
        return datetime.fromisoformat(str(v)).isoformat()
    if kind == "boolean":
        if (yes := F._typed(F.YESNO, v)) is None:
            raise ValueError(v)
        return yes
    return v if isinstance(v, str) or kind in library.LOOSE else lists.text(v) if isinstance(v, list) else str(v)


def record(o: Any, values: dict, columns: dict[str, str | None]) -> dict:
    out: dict[str, Any] = {"id": o.id, "type_id": o.object_type_id, "title": o.title, "values": {}}
    odd = {}
    for name, kind in columns.items():
        try:
            out["values"][name] = said(kind, values.get(name))
        except (ValueError, ArithmeticError):  # a file said "to follow" where an amount belongs
            out["values"][name], odd[name] = None, str(lists.text(values.get(name)))[:200]
    return {**out, "unreadable": odd} if odd else out


def columns_for(conn: Connection, ws: str, q: Columns, view: View, rows: Rows, tell_hidden: bool) -> tuple[M.MeasureDefinition, Any, dict[str, str | None], list[str]]:
    """What is asked, about what, the columns with their kinds, and those that are left out. ``tell_hidden``: columns that this
    reader may not see are named instead of refused. A page is made once for people with different rights, and has to tell an
    empty value from one that is not shown."""
    _only_theirs(q, rows)
    d, about = E._about(conn, ws, q.steps[-1], view)
    kinds = {p["name"]: p.get("type") for p in E._seen(about, view, rows)}
    columns = [*kinds] if q.columns is None else list(dict.fromkeys(q.columns))
    hidden = [c for c in columns if c not in kinds and c in {p["name"] for p in about.properties}] if tell_hidden else []
    columns = [c for c in columns if c not in hidden]
    if odd := next((c for c in (*columns, *([q.sort] if q.sort else [])) if c not in kinds), None):
        raise ActionError(f"{odd!r} is not a property of {about.name}")
    return d, about, {c: kinds[c] for c in columns}, hidden


def page(conn: Connection, ws: str, q: Page, view: View, rows: Rows = E.EVERY_ROW, tell_hidden: bool = False) -> dict:
    d, about, chosen, hidden = columns_for(conn, ws, q, view, rows, tell_hidden)
    return {**_page(conn, ws, q, view, rows, d, about, chosen), **({"hidden": hidden} if tell_hidden else {})}


def _page(conn: Connection, ws: str, q: Page, view: View, rows: Rows, d: M.MeasureDefinition, about: Any, chosen: dict[str, str | None]) -> dict:
    among = onward(conn, ws, q, view, rows)
    if q.sort:
        start = _place(q.after)
        found = in_order(M._matching(conn, ws, d, about, Counter(), also=[*chosen, q.sort], seen=rows, of=None if among is None else E._Given(among)), q)
        return {"objects": [record(o, v, chosen) for o, v in found[start:start + q.size]],
                "next": str(start + q.size) if start + q.size < len(found) else None}
    last, out = q.after or "", []
    waiting = None if among is None else sorted(rows.among(conn, ws, among))
    for _ in range(PARTS):
        part = M.after(conn, ws, d, about, last, PART, rows) if waiting is None else [i for i in waiting if i > last][:PART]
        if part:
            out += sorted(M._matching(conn, ws, d, about, Counter(), also=[*chosen], seen=rows, of=E._Given({*part})), key=lambda r: r[0].id)
        if len(out) > q.size:
            out = out[:q.size]
            return {"objects": [record(o, v, chosen) for o, v in out], "next": out[-1][0].id}
        if len(part) < PART:
            return {"objects": [record(o, v, chosen) for o, v in out], "next": None}
        last = part[-1]
        if len(out) == q.size:
            break
    return {"objects": [record(o, v, chosen) for o, v in out], "next": last}


def in_order(found: Iterable[tuple[Any, dict]], q: Columns) -> list[tuple[Any, dict]]:
    """In the order that was asked for, or else in one that stays the same."""
    if not q.sort:
        return sorted(found, key=lambda r: r[0].id)
    return E._sorted([*found], E.Exploration.model_construct(sort=q.sort, descending=q.descending), {q.sort})


def _place(after: str | None) -> int:
    if after is None:
        return 0
    if not after.isascii() or not after.isdigit() or len(after) > 9:
        raise ActionError("Send as 'after' what 'next' said on the page before, with the same sort order")
    return int(after)


def total(conn: Connection, ws: str, q: Sum, view: View, rows: Rows = E.EVERY_ROW) -> dict:
    _only_theirs(q, rows)
    s = q.steps[-1]
    try:
        d = M.MeasureDefinition(kind="metric", name="asked_for", title="Asked for", object_type_id=s.object_type_id, conditions=s.conditions,
                                **q.model_dump(exclude={"steps", "ids", "among", "worked_out"}))
    except ValidationError as exc:  # such as a sum that does not say of what
        raise ActionError("; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors()), 422) from exc
    among = onward(conn, ws, q, view, rows)
    out = M._public(M._tally(conn, ws, d, view=view, seen=rows, of=None if among is None else E._Given(among)))
    return {k: _whole(v) for k, v in (M.for_limited(out) if rows.limited else out).items()}


def _whole(v: Any) -> Any:
    """A value as text where a program could lose digits, also inside groups."""
    if isinstance(v, dict):
        return {k: _whole(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_whole(x) for x in v]
    return format(v, "f") if isinstance(v, Decimal) else AX.exact(v)


def ask(conn: Connection, g: dict, name: str, body: Input, only_try: bool) -> dict:
    """Ask for an action, for the person of a page or for a program. The caller rolls it back after ``only_try``."""
    _allow(g["only"], "actions", name)
    _about_chosen(conn, g["workspace_id"], body, g["only"])
    view, rows = _eyes(conn, g)
    out = run_as(conn, g, name, body, view, rows, only_try) if "user" in g else request(conn, g["workspace_id"], name, body, g, view, only_try)
    return {"id": None, "action": name, "status": "possible", "object_id": body.object_id} if only_try else out


def takes_files(conn: Connection, g: dict, name: str) -> None:
    """Refuse a file for an action that this token, or this person, cannot ask for or that takes none."""
    if "propose" not in g["scopes"]:
        raise ActionError(ONLY_READS, 403)
    _allow(g["only"], "actions", name)
    view, rows = _eyes(conn, g)
    if "user" in g:
        _may_act(g, rows)
    a = T.action_types.c
    d = conn.execute(sa.select(a.definition).where(a.workspace_id == g["workspace_id"], a.name == name, a.status == "active")).scalar()
    if d is None or name in view.actions:
        raise ActionError(f"There is no action named {name!r}", 404)
    if not any(p.type == "file" for p in AX.ActionDefinition.model_validate(d).parameters):
        raise ActionError(f"The action {name!r} takes no file", 422)


def _may_act(g: dict, rows: Rows) -> None:
    if rows.limited:
        raise ActionError(NOT_FOR_LIMITED, 403)
    if ROLES[g["role"]] < ROLES["editor"]:
        raise ActionError("This action needs the editor role", 403)


def run_as(conn: Connection, g: dict, name: str, body: Input, view: View, rows: Rows, only_try: bool) -> dict:
    """An action of the person who signed in to a page: done at once or waiting, as it would be in DataGram."""
    ws, user = g["workspace_id"], g["user"]
    _may_act(g, rows)
    who = hashlib.sha256(f"{g['page_id']} {user['id']}".encode()).hexdigest()[:12]
    run = AX.submit(conn, ws, name, body.object_id, body.parameters, submitted_by=user["email"], user=user, role=g["role"], view=view, note=body.why, only_try=only_try,
                    idempotency_key=f"page:{who}:{body.key}" if body.key and not only_try else None)
    if not run["repeated"]:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=user["id"], action=f"action_run.{run['status']}", target=run["id"],
                                                    detail=jsonable({"action": name, "object_id": body.object_id, "web_page": g["name"]}), created_at=T.now()))
    return _state(run)


def _run_seen(conn: Connection, g: dict, run: Any) -> bool:
    """Whether the person on a page may see this action now, and the record that it is about. They may have lost it since they asked."""
    ws, o = g["workspace_id"], T.objects.c
    view, rows = _eyes(conn, g)
    if not AX.seen_runs(conn, ws, view, T.action_runs.c.id == run["id"]):
        return False
    of_type = conn.execute(sa.select(o.object_type_id).where(o.workspace_id == ws, o.id == run["object_id"])).scalar()
    return of_type is None or of_type in g["only"].types and run["object_id"] in rows.among(conn, ws, {run["object_id"]})


def _sender(g: dict) -> str:
    """Who asks, as it stands on a run and on a file."""
    return g["user"]["email"] if "user" in g else f"agent:{g['name']}"


def request(conn: Connection, ws: str, name: str, body: Input, g: dict, view: View, only_try: bool) -> dict:
    actor = _sender(g)
    with outside.for_a_program():
        run = AX.submit(conn, ws, name, body.object_id, body.parameters, submitted_by=actor, user=None, role=None, view=view,
                        note=body.why, only_try=only_try, files=True,
                        idempotency_key=f"api:{hashlib.sha256(actor.encode()).hexdigest()[:12]}:{body.key}" if body.key and not only_try else None)
    if not run["repeated"]:
        conn.execute(T.audit_events.insert().values(workspace_id=ws, actor_id=None, action="api.action_submitted", target=run["id"],
                                                    detail=jsonable({"actor": actor, "action": name}), created_at=T.now()))
    # Another token of this name may have asked for the same before, and then both did.
    r = T.token_runs
    if conn.execute(sa.select(r.c.run_id).where(r.c.run_id == run["id"], r.c.token_id == g["id"])).first() is None:
        try:
            with conn.begin_nested():
                conn.execute(r.insert().values(run_id=run["id"], token_id=g["id"]))
        except IntegrityError:
            pass  # the same request, sent twice at once
    return _state(run)


def _about_chosen(conn: Connection, ws: str, body: Input, only: Chosen | None) -> None:
    o = T.objects.c
    if only is not None and body.object_id is not None and conn.execute(
            sa.select(o.id).where(o.workspace_id == ws, o.id == body.object_id, o.object_type_id.in_(only.types))).first() is None:
        raise ActionError("This token opens no record with that id", 403)


def _still_fits(conn: Connection, ws: str, name: str, only: Chosen | None) -> None:
    """A function can be changed after the token was made, so what it takes and gives is looked at each time."""
    if only is None:
        return
    names = [{"name": t["name"]} for i, t in G._type_map(conn, ws).items() if i in only.types]
    for f in ASK.offered(conn, ws):
        if f.name == name and not library.usable({"types": names, "functions": [{"gives": f.gives, "inputs": CF._described(f)["inputs"]}]}):
            raise ActionError("This function now takes or gives records of a type that this token does not open", 403)


def _without_others(conn: Connection, ws: str, answer: dict, only: Chosen) -> dict:
    """What a function answered, without the names of records that it only looked at, of types that the token does not open."""
    names = {t["name"] for i, t in G._type_map(conn, ws).items() if i in only.types}
    if any(r["type"] not in names for r in answer["records"] or ()):
        raise ActionError("This token does not open the type of the records that it gives", 403)
    seen = answer["looked_at"]
    return {**answer, "looked_at": {**seen, "records": [r for r in seen["records"] if r["type"] in names]}}


def _state(run: Any) -> dict:
    return {"id": run["id"], "action": run["action_name"], "status": run["status"], "object_id": run["object_id"]}


# --------------------------------------------------------------------------- what there is
def describe(conn: Connection, ws: str, only: Chosen | None = None, view: View | None = None) -> dict:
    """The types, links, actions, functions and metrics as a program sees them, in an order that stays the same, with a
    ``version`` that changes when any of it does. A program sees what an agent sees, unless ``view`` says more."""
    view, types, links = View.load(conn, ws) if view is None else view, G._type_map(conn, ws), G._link_type_map(conn, ws)
    ways, kinds = DL.ways(conn, ws), []
    for t in sorted((t for t in types.values() if t["status"] != "rejected"), key=lambda t: (t["name"].casefold(), t["id"])):
        if (about := F.target(conn, ws, t["id"])) is None:
            continue
        seen = E._seen(about, view)
        names = {p["name"] for p in seen}
        kinds.append({
            "id": t["id"], "name": t["name"], "description": t.get("description") or "",
            "key": t["key_property"] if t["key_property"] in names else None,
            "properties": [{"name": p["name"], "type": p.get("type") or "text", "description": "" if view.hides(t["id"], p["name"]) else p.get("description") or ""}
                           for p in seen],
            "links": []})
    there = {t["id"] for t in kinds}
    for t in kinds:
        t["links"] = _links(types, links, ways, t["id"], there if only is None else there & set(only.types))
    shapes = []
    for i in sorted(I.list_interfaces(conn, ws), key=lambda i: (i["name"].casefold(), i["id"])):
        covers = [x["object_type_id"] for x in i["implementations"]]
        if i["problem"] is None and there.issuperset(covers) and (about := I.target(conn, ws, i["id"])):
            shapes.append({"id": i["id"], "name": i["name"], "description": i["description"], "types": covers,
                           "properties": [{"name": p["name"], "type": p.get("type") or "text", "description": ""} for p in E._seen(about, view)]})
    there |= {i["id"] for i in shapes}
    shared = I.leads(conn, ws) if shapes else {}
    for i in shapes:
        i["links"] = [{"id": x.name, "name": x.name, "type_id": x.type_id, "back": False} for x in shared.get(i["id"], ()) if x.type_id in there]
    actions = [{"name": d["name"], "title": d["title"], "description": d["description"], "applies_to": [i for i in (*d["applies_to"], *([d["object_type_id"]] if d["starts_from"] == "object" and d["object_type_id"].startswith("if_") else [])) if i in there],
                "needs_object": d["starts_from"] == "object", "one_of": d["applies_to_names"] if d["starts_from"] != "object" and d["object_type_id"].startswith("if_") else [],
                "parameters": [{**p.model_dump(include={"name", "type", "choices", "several", "object_type_id"}),
                                "description": p.label or p.name.replace("_", " "), "needed": p.required and not p.asked_if} for p in inputs]}
               for d in AX.list_action_types(conn, ws, view) if d["applies_to"]
               for inputs in [[AX.Parameter.model_validate(p) for p in d["parameters"]]]]
    functions = [{"name": f.name, "description": f.about, "gives": f.gives, "inputs": CF._described(f)["inputs"]} for f in ASK.offered(conn, ws)]
    metrics = [{"name": m["name"], "title": m["title"], "description": m["description"]} for m in _measures(conn, ws, view)]
    out = {"types": kinds, "interfaces": shapes, **{k: sorted(v, key=lambda x: str(x["name"])) for k, v in (("actions", actions), ("functions", functions), ("metrics", metrics))}}
    if only is not None:
        out = limited(out, only)
    return {"version": hashlib.sha256(json.dumps(jsonable(out), sort_keys=True).encode()).hexdigest()[:12], **out}


def of_page(conn: Connection, ws: str, only: Chosen) -> dict:
    """What the library of a page is made from. The same for everybody, so it also names properties that some people will not see."""
    return describe(conn, ws, only, EVERYTHING)


def for_person(conn: Connection, g: dict) -> dict:
    """What there is on a page for the person who signed in, with the version of the page's library."""
    ws, only, (view, rows) = g["workspace_id"], g["only"], _eyes(conn, g)
    if rows.limited:
        given = {m["name"] for m in M.for_member(conn, ws, g["user"]["id"], view, rows)}
        only = only.model_copy(update={"types": [t for t in only.types if t in rows.types], "actions": [], "functions": [],
                                       "metrics": [m for m in only.metrics if m in given]})
    may = {d["name"] for d in AX.list_action_types(conn, ws, view) if ROLES[g["role"]] >= ROLES[d["required_role"]]}
    only = only.model_copy(update={"actions": [a for a in only.actions if a in may]})
    out = describe(conn, ws, only, view)
    if rows.limited:  # an interface is about several types, which nobody reads together who sees only some records
        out["interfaces"] = []
    return {**out, "version": of_page(conn, ws, g["only"])["version"]}


def _measures(conn: Connection, ws: str, view: View) -> list[dict]:
    """The metrics a program may ask for. Their values are not worked out for a list of names."""
    out = []
    for r in conn.execute(sa.select(T.measures).where(T.measures.c.workspace_id == ws, T.measures.c.kind == "metric")).mappings():
        if r["name"] in view.measures:
            continue
        try:
            d = M.MeasureDefinition.model_validate(r["definition"])
            M._check_references(conn, ws, d, view)
            M._formula(conn, ws, d, view)
        except ActionError:
            continue
        out.append(r["definition"])
    return out


# --------------------------------------------------------------------------- the routes
def build_program_router(rt: Runtime) -> APIRouter:
    from . import fixed_lists as FL  # they build on this module
    from . import packages
    from . import watching as W
    router = APIRouter(prefix="/api/dg", tags=["DataGram programs"], dependencies=[Depends(guard(rt.engine))])

    def installer(request: Request) -> dict:
        """The same for pip, which sends the token as the password of a name that does not matter."""
        scheme, _, sent = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return grant(request)
        try:
            return grant(request, base64.b64decode(sent, validate=True).decode().partition(":")[2])
        except ValueError as exc:
            raise HTTPException(401, "Send the token as the password", {"www-authenticate": 'Basic realm="datagram"'}) from exc

    def bearer(request: Request) -> dict:
        return grant(request)

    def grant(request: Request, token: str | None = None, again: bool = False) -> dict:
        """The token's workspace and scopes. Another site cannot use one, because whoever opened the page could read it there,
        but the site of a registered page can use the session of the person who signed in to it. ``again`` is for another look at a
        request that was counted already."""
        origin = request.headers.get("origin")
        elsewhere = origin is not None and urllib.parse.urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()
        scheme, _, sent = request.headers.get("authorization", "").partition(" ")
        token = (token if token is not None else sent if scheme.lower() == "bearer" else "").strip()
        of_person = token.startswith(OP.ACCESS)
        if elsewhere and not of_person:
            raise HTTPException(403, "Requests from other web pages are not accepted")
        with rt.engine.begin() as conn:
            found = OP.authenticate(conn, token) if of_person else authenticate(conn, token) if token else None
            if found is None:
                raise HTTPException(401, "The session has ended. Sign in again" if of_person else "Send a token that is valid as: Authorization: Bearer <token>",
                                    {"www-authenticate": 'Bearer realm="datagram"'})
            if of_person:
                if elsewhere and origin not in {OP.origin_of(u) for u in found["returns"]}:
                    raise HTTPException(403, "This session belongs to another web page")
                return found
            t = T.agent_tokens
            if not again:
                conn.execute(t.update().where(t.c.id == found["id"]).values(last_used_at=T.now(), calls=t.c.calls + 1))
            if Rows.load(conn, found["workspace_id"], None, "viewer").limited:
                raise HTTPException(403, CLOSED)
        return found

    @contextmanager
    def reading(one_moment: bool = False) -> Iterator[Connection]:
        try:
            with T.one_moment(rt.engine) if one_moment else rt.engine.connect() as conn:
                yield conn
        except ActionError as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    def write(ws: str, language: library.Language, conn: Connection, only: Chosen | None, page: dict | None = None) -> Response:
        text = library.write(language, describe(conn, ws, only) if page is None else of_page(conn, ws, Chosen.model_validate(page["chosen"])),
                             rt.settings.public_url or "", page)
        return PlainTextResponse(text, headers={"content-disposition": f'attachment; filename="{library.FILES[language]}"', "cache-control": "no-store",
                                                "x-content-type-options": "nosniff"})

    @router.get("/v1/ontology")
    def ontology(g: dict = Depends(bearer)) -> dict:
        with reading() as conn:
            return jsonable(for_person(conn, g) if "user" in g else describe(conn, g["workspace_id"], g["only"]))

    @router.get("/v1/me")
    def me(g: dict = Depends(bearer)) -> dict:
        """Who signed in to the page. A program is nobody."""
        if "user" not in g:
            raise HTTPException(404, "This token belongs to a program, not to a person")
        return jsonable({"name": g["user"]["name"], "email": g["user"]["email"], "role": g["role"], "until": g["expires_at"]})

    @router.post("/v1/sign-out")
    def sign_out(g: dict = Depends(bearer)) -> dict:
        if "user" not in g:
            raise HTTPException(404, "This token belongs to a program, not to a person")
        with rt.engine.begin() as conn:
            OP.end(conn, g["id"])
        return {"ok": True}

    @router.get("/v1/library/{language}")
    def own_library(language: library.Language, g: dict = Depends(bearer)) -> Response:
        if "user" in g:
            raise HTTPException(403, "An owner downloads the library of a page")
        with reading() as conn:
            return write(g["workspace_id"], language, conn, g["only"])

    @router.post("/v1/objects")
    def objects(body: Page, g: dict = Depends(bearer)) -> dict:
        with reading(body.fixed) as conn:
            with asked(conn, g, body) as (view, rows):
                if body.fixed:
                    who = g["user"]["id"] if "user" in g else g["id"]
                    return FL.go_on(conn, g["workspace_id"], body, who, view, rows, g["only"], "user" in g) if body.after else FL.begin(
                        rt.engine, conn, g["workspace_id"], body, who, view, rows, g["only"], "user" in g)
                return jsonable(page(conn, g["workspace_id"], body, view, rows, tell_hidden="user" in g))

    @router.get("/v1/objects/{type_id}/{oid}/files/{aid}")
    def attached_file(type_id: Id, oid: Id, aid: Id, g: dict = Depends(bearer)) -> Response:
        """A file that the record has now. It is found by reading the record as ``/v1/objects`` does, so whoever cannot read the
        property there does not get the file here."""
        ws, user = g["workspace_id"], g.get("user")
        with reading() as conn:
            q = Page(steps=[E.Step(object_type_id=type_id)], ids=[oid], size=1)
            _within(conn, ws, q, g["only"])
            kinds = {p["name"]: p.get("type") for t in [G._type_map(conn, ws).get(type_id)] if t for p in t["properties"]}
            found = page(conn, ws, q, *_eyes(conn, g))["objects"]
            has = {name for r in found for name, v in r["values"].items() if attached.holds(kinds.get(name)) and aid in attached.numbers(v)}
            a = next((a for a in attached.of(conn, ws, oid) if a["id"] == aid and a["property"] in has and not a["deleted_at"]), None) if has else None
            if a is None:
                raise HTTPException(404, "This record has no such file")
            if labels.closes_unread(conn, ws, g["role"] if user else "agent", user["id"] if user else None):  # nobody looks for what a label covers in it
                raise HTTPException(403, "A security label covers what files can contain, so this one is not handed out")
        try:
            body = rt.store.read(a["storage_key"], attached.MAX_BYTES)
        except (StorageError, OSError) as exc:
            raise HTTPException(502, "The file could not be read. Try again") from exc
        with rt.engine.begin() as conn:  # before it leaves
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=user["id"] if user else None, action="object.file_downloaded", target=oid, created_at=T.now(),
                detail={"property": a["property"], "attachment": aid, "through": g["name"]}))
        return Response(body, media_type="application/octet-stream", headers={
            "content-disposition": "attachment", "cache-control": "private, no-store", "x-content-type-options": "nosniff"})

    @router.post("/v1/watch")
    async def watch(body: Watch, request: Request, g: dict = Depends(bearer)) -> dict:
        """The same records again, if anything about them changed since the answer that ``seen`` names. With ``wait`` it comes as soon
        as something did."""
        who = g["user"]["id"] if "user" in g else g["id"]

        def ask(first: bool) -> dict:
            now = g if first else grant(request, again=True)
            with reading() as conn, asked(conn, now, body) as (view, rows):
                return W.news(conn, now["workspace_id"], body, who, view, rows, tell_hidden="user" in now)
        return await W.held(ask, who, request, body.wait) if body.wait else await run_in_threadpool(ask, True)

    @router.post("/v1/watch/many")
    async def watch_many(body: WatchMany, request: Request, g: dict = Depends(bearer)) -> dict:
        """The same for several lists in one question. It is answered as soon as there is news about any of them. A list that cannot be
        read says why in ``problem``, and the others go on."""
        who = g["user"]["id"] if "user" in g else g["id"]

        def one(conn: Connection, now: dict, said: dict, moment: list) -> dict:
            try:
                q = Followed.model_validate(said)
                with asked(conn, now, q) as (view, rows):
                    return W.news(conn, now["workspace_id"], q, who, view, rows, tell_hidden="user" in now, moment=moment)
            except ValidationError as exc:
                return {"problem": "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()), "status": 422}
            except ActionError as exc:
                return {"problem": str(exc), "status": exc.status}

        def ask(first: bool) -> dict:
            now = g if first else grant(request, again=True)
            with reading() as conn:
                moment = W.changes(conn, now["workspace_id"])  # before anything is read, so that no change is missed
                return {"lists": [one(conn, now, x, moment) for x in body.lists]}
        return await W.held(ask, who, request, body.wait, len(body.lists)) if body.wait else await run_in_threadpool(ask, True)

    @router.post("/v1/aggregate")
    def aggregate(body: Sum, g: dict = Depends(bearer)) -> dict:
        with reading() as conn, asked(conn, g, body) as (view, rows):
            return jsonable(total(conn, g["workspace_id"], body, view, rows))

    @router.post("/v1/functions/{name}")
    def function(name: str, body: ASK.AskBody, g: dict = Depends(bearer)) -> dict:
        with reading() as conn:
            _allow(g["only"], "functions", name)
            _still_fits(conn, g["workspace_id"], name, g["only"])
            view, rows = _eyes(conn, g)
            if rows.limited:
                raise ActionError(NOT_FOR_LIMITED, 403)
            with nullcontext() if "user" in g else outside.for_a_program():
                out = ASK.ask(conn, g["workspace_id"], name, body.inputs, view)
            return jsonable(out if g["only"] is None else _without_others(conn, g["workspace_id"], out, g["only"]))

    @router.get("/v1/metrics/{name}")
    def metric(name: str, g: dict = Depends(bearer)) -> dict:
        with reading() as conn:
            _allow(g["only"], "metrics", name)
            view, rows = _eyes(conn, g)
            found = [m for m in M.for_member(conn, g["workspace_id"], g["user"]["id"], view, rows) if m["name"] == name] if rows.limited else M.list_measures(
                conn, g["workspace_id"], view, name)
            if not found or found[0]["kind"] != "metric":
                raise ActionError(f"There is no metric named {name!r}", 404)
            if found[0]["problem"] or found[0]["result"] is None:
                raise ActionError(found[0]["problem"] or "This metric has no value", 409)
            return jsonable(_whole(found[0]["result"]))

    @router.post("/v1/actions/{name}")
    def action(name: str, body: Asked, g: dict = Depends(bearer)) -> dict:
        if "propose" not in g["scopes"]:
            raise HTTPException(403, ONLY_READS)
        with ask_model.noted(rt.engine, g["user"]["id"] if "user" in g else None), reading() as conn, conn.begin() as work:
            out = ask(conn, g, name, body, body.check_only)
            if body.check_only:
                work.rollback()
        return jsonable(out)

    @router.post("/v1/batch")
    def batch(body: Together, g: dict = Depends(bearer)) -> dict:
        """Several actions, one after the other: all of them are asked for, or none. A later one finds what an earlier one did, where
        that needed no approval. Each that needs one is decided by itself."""
        if "propose" not in g["scopes"]:
            raise HTTPException(403, ONLY_READS)
        runs = []
        with ask_model.noted(rt.engine, g["user"]["id"] if "user" in g else None), reading() as conn, conn.begin() as work:
            for n, one in enumerate(body.asks, 1):
                try:
                    runs.append(ask(conn, g, one.action, one, body.check_only))
                except ActionError as exc:
                    raise ActionError(f"Nothing was asked for, because of number {n}, {one.action}: {exc}", exc.status) from exc
                except sa.exc.OperationalError as exc:  # two that change the same records in another order: PostgreSQL stops one
                    if getattr(exc.orig, "sqlstate", None) != "40P01":
                        raise
                    raise ActionError("Nothing was asked for, because somebody else is changing the same records. Send it again", 409) from exc
            if body.check_only:
                work.rollback()
        return jsonable({"runs": runs})

    @router.post("/v1/actions/{name}/files")
    async def file_for_action(name: str, request: Request, filename: str = Query(max_length=300), g: dict = Depends(bearer)) -> dict:
        """Send a file for an input of an action. The value that this returns is what the action is given. Only who sent it can use
        it, once, and without an action it is deleted after a day."""
        ws, by = g["workspace_id"], _sender(g)

        def allowed(conn: Connection, size: int) -> None:
            takes_files(conn, g, name)
            attached.room(conn, ws, size, rt.settings.workspace_quota_bytes)
            if attached.waiting(conn, ws, by) >= MAX_FILES:
                raise ActionError(f"{MAX_FILES} files wait for an action already. Ask for the actions first", 409)

        def before() -> None:
            attached.clear_away(rt.engine, rt.store, ws)  # first, as it can be what makes room
            with rt.engine.connect() as conn:
                allowed(conn, 0)

        def tell(conn: Connection, aid: str) -> None:
            conn.execute(T.audit_events.insert().values(
                workspace_id=ws, actor_id=g["user"]["id"] if "user" in g else None, action="action.file_uploaded", target=aid,
                detail={"action": name, "through": g["name"]}, created_at=T.now()))
        try:
            await run_in_threadpool(before)
            clean, body = attached.clean_name(filename), await attached.taken_in(request.stream(), rt.settings.max_file_bytes)
            return await run_in_threadpool(attached.wait_for_action, rt.engine, rt.store, ws, clean, body, by, allowed, tell)
        except (ActionError, attached.AttachError) as exc:
            raise HTTPException(exc.status, str(exc)) from exc

    @router.get("/v1/runs/{rid}")
    def run(rid: str, g: dict = Depends(bearer)) -> dict:
        """What became of an action that this token, or this person, asked for."""
        r, by = T.action_runs.c, T.token_runs.c
        ask = sa.select(T.action_runs).where(r.workspace_id == g["workspace_id"], r.id == rid)
        ask = ask.where(r.submitted_by_id == g["user"]["id"], r.action_name.in_(g["only"].actions)) if "user" in g else ask.join(
            T.token_runs, by.run_id == r.id).where(by.token_id == g["id"])
        with reading() as conn:
            found = conn.execute(ask).mappings().first()
            if found is None or "user" in g and not _run_seen(conn, g, found):
                raise ActionError("This token has not asked for that", 404)
            return jsonable(_state(found))

    @contextmanager
    def owned(ws: str, request: Request, for_people: bool = False) -> Iterator[tuple[Connection, dict]]:
        """``for_people``: for a page, where a label closes a kind of record only to those who do not hold it."""
        require_csrf(request)
        user = user_from_request(rt.engine, request)
        with reading() as conn:
            require_role(conn, ws, user, "owner")
            if for_people:
                OP.check_owner(conn, ws, user["id"])
            elif Rows.load(conn, ws, None, "viewer").limited:
                raise ActionError(CLOSED, 409)
            yield conn, user

    @router.get("/workspaces/{ws}/library")
    def parts(ws: str, request: Request, for_people: bool = False) -> dict:
        """What an owner can choose from for a token that opens only some parts, or for a page where people sign in. There it is
        what the owner sees, also where no agent may."""
        with owned(ws, request, for_people) as (conn, user):
            what = describe(conn, ws, view=View.load(conn, ws, "owner", user["id"]) if for_people else None)
        return {"types": [{"id": t["id"], "name": t["name"]} for t in what["types"]], "functions": [{"name": f["name"]} for f in what["functions"]],
                **{k: [{"name": x["name"], "title": x["title"]} for x in what[k]] for k in ("actions", "metrics")}}

    @router.get("/workspaces/{ws}/library/{language}")
    def for_an_owner(ws: str, language: library.Language, request: Request, token: str | None = None, page: str | None = None) -> Response:
        """The library of the whole workspace, or with the id of a token or a web page of what that one opens."""
        with owned(ws, request, page is not None) as (conn, _):
            if page is not None:
                if language != "typescript":
                    raise ActionError("A web page runs TypeScript, so its library is only there in that", 422)
                return write(ws, language, conn, None, OP.one(conn, ws, page))
            t = T.agent_tokens.c
            if token is not None and conn.execute(sa.select(t.id).where(t.workspace_id == ws, t.id == token)).first() is None:
                raise ActionError("There is no token with that id", 404)
            return write(ws, language, conn, None if token is None else reach_of(conn, token))

    packages.add_routes(router, rt, installer)
    return router
