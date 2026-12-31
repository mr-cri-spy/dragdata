"""Cases that a function has to get right, for one that reads records or asks another system or a model. Like AIP Evals in Foundry.

A function on values is saved with examples, and one of them that comes out different stops the change. That is no use where the
answer depends on records that change, or on a model that can word it in another way. So these are kept beside the function: an
owner tries them when they like, with the newest version or an earlier one, and sees which version gets more of them right.

* **Right can be loose**: a number that is near enough, a text that says certain words, a list that has certain values.
* **It runs as it does for everyone**: as the owner who tries it, or as any member where a model or a change is part of it.
* **What it gave is not kept**, only whether it was right, as it can hold values that not every owner may see. A reader from whom
  anything is hidden cannot open the cases at all (``visibility.guard``).
"""
from __future__ import annotations

from collections import Counter
from decimal import Decimal
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import asking as ASK
from . import code_functions as CF
from . import db as T
from . import small_python as P
from .actions import ActionError, Scalar, _Strict
from .by_function import World
from .checked import _plain, _says
from .visibility import View

C, R = T.function_cases, T.function_case_tries
MOST = 50  # of one function
_LIST = P.list_of("")


class Case(_Strict):
    inputs: dict[str, Scalar | None | list[Scalar | None]] = Field(default_factory=dict, max_length=P.MAX_INPUTS)
    how: Literal["same", "near", "has"] = "same"
    gives: Scalar | None | list[Scalar | None] = None  # records by their titles, which stay when a file is loaded again
    within: float | None = Field(default=None, ge=0, le=1e15)  # for near

    @model_validator(mode="after")
    def _shape(self) -> Case:
        if (self.how == "near") != (self.within is not None):
            raise ValueError("say how far a number may be off, for one that only has to be near")
        empty = self.gives in (None, []) or isinstance(self.gives, str) and not self.gives.strip()
        if self.how != "same" and (empty or isinstance(self.gives, list) and None in self.gives):
            raise ValueError("say what it has to give")
        return self


# --------------------------------------------------------------------------- comparing
def _wanted(f: P.Function, case: Case) -> Any:
    """What it has to give, as the kind that the function gives. Refuses what it could never give."""
    many, what = f.gives.startswith(_LIST), f"What {f.name} has to give"
    kind = f.gives.removeprefix(_LIST)
    if case.how == "near" and f.gives != P.NUMBER:
        raise ActionError(f"{f.name} gives a {f.gives}, and only a number can be near")
    if case.how == "has" and not many and kind != P.TEXT:
        raise ActionError(f"{f.name} gives a {f.gives}, and only a text or a list can have something in it")
    if not kind.endswith(P.RECORD):
        return CF._value(case.gives, f.gives, what)
    titles = case.gives if isinstance(case.gives, list) else [] if case.gives in (None, "") else [case.gives]
    if any(not isinstance(t, str) or not t.strip() for t in titles) or len(titles) > ASK.MAX_SHOWN or (not many and len(titles) > 1):
        raise ActionError(f"{what} is {f'up to {ASK.MAX_SHOWN} records' if many else 'one record'}, by their titles")
    return titles


def _right(f: P.Function, case: Case, out: dict) -> bool:
    want = _wanted(f, case)
    if out["records"] is not None:
        need, found = Counter(map(_plain, want)), Counter(_plain(r["title"]) for r in out["records"])
        return not need - found and (case.how == "has" or len(want) == out["of"])
    got = out["value"]
    if isinstance(want, list):
        if got is None:
            return False  # no list is not an empty one
        have = [None if v is None else CF._value(v, f.gives.removeprefix(_LIST), f.name) for v in got]
        if case.how == "same":
            return len(want) == len(have) and all(_one(a, b) for a, b in zip(have, want))
        for w in want:
            if (at := next((i for i, v in enumerate(have) if _one(v, w)), None)) is None:
                return False
            del have[at]
        return True
    if case.how == "has":
        return _says(str(got or ""), str(want))
    got = CF._value(got, f.gives, f.name)
    if case.how == "near":
        return got is not None and abs(got - want) <= Decimal(str(case.within))
    return _one(got, want)


def _one(a: Any, b: Any) -> bool:
    if isinstance(a, str) and isinstance(b, str):
        return _plain(a) == _plain(b)
    return CF._same(a, b)


# --------------------------------------------------------------------------- keeping them
def _function(conn: Connection, ws: str, name: str) -> P.Function:
    f = ASK._found(CF.ready(conn, ws), name, ())
    if not f.on_records:
        raise ActionError(f"{f.name} works on values alone, so its examples say what it has to give")
    return f


def _row(conn: Connection, ws: str, name: str, cid: str) -> Any:
    row = conn.execute(sa.select(C).where(C.c.workspace_id == ws, C.c.function == name, C.c.id == cid)).first()
    if row is None:
        raise ActionError("This case is not there any more", 404)
    return row


def save(conn: Connection, ws: str, name: str, body: Case, user: dict, view: View, cid: str | None = None) -> str:
    CF._lock(conn, ws)
    f = _function(conn, ws, name)
    ASK._found({name: f}, name, body.inputs)
    world = World(conn, ws, view, "you")
    for n, kind, blank in f.inputs:
        ASK._input(world, n, kind, blank or n in f.gaps, body.inputs.get(n))
    _wanted(f, body)
    values = {"definition": body.model_dump(mode="json"), "updated_by": user["email"], "updated_at": T.now()}
    if cid:
        _row(conn, ws, name, cid)
        conn.execute(C.update().where(C.c.id == cid).values(**values))
        conn.execute(R.delete().where(R.c.case_id == cid))  # it was another case
        return cid
    if conn.execute(sa.select(sa.func.count()).select_from(C).where(C.c.workspace_id == ws, C.c.function == name)).scalar_one() >= MOST:
        raise ActionError(f"A function can have {MOST} cases. Delete one first", 409)
    cid = T.new_id("fc")
    conn.execute(C.insert().values(id=cid, workspace_id=ws, function=name, created_at=T.now(), **values))
    return cid


def delete(conn: Connection, ws: str, name: str, cid: str) -> None:
    _row(conn, ws, name, cid)
    conn.execute(R.delete().where(R.c.case_id == cid))
    conn.execute(C.delete().where(C.c.id == cid))


def _versions(conn: Connection, ws: str, name: str) -> dict[int, str]:
    """The versions since it was last deleted, the newest first."""
    c, out = CF.C.c, {}
    for r in conn.execute(sa.select(c.version, c.code, c.deleted).where(c.workspace_id == ws, c.name == name).order_by(c.version.desc())):
        if r.deleted:
            break
        out[r.version] = r.code
    return out


def listed(conn: Connection, ws: str, name: str, view: View) -> dict:
    f = _function(conn, ws, name)
    rows = list(conn.execute(sa.select(C).where(C.c.workspace_id == ws, C.c.function == name).order_by(C.c.created_at, C.c.id)))
    tries: dict[str, dict[int, Any]] = {}
    for t in conn.execute(sa.select(R).where(R.c.case_id.in_([r.id for r in rows]))):
        tries.setdefault(t.case_id, {})[t.version] = t
    o = T.objects.c
    ids = {v for r in rows for n, kind, _ in f.inputs if kind.endswith(P.RECORD) and isinstance(v := r.definition["inputs"].get(n), str)}
    titles = {i: t for i, t in conn.execute(sa.select(o.id, o.title).where(o.workspace_id == ws, o.id.in_(ids), o.status == "active"))} if ids else {}
    versions = [{"version": v, "right": sum(t[v].right for t in tries.values() if v in t), "tried": sum(v in t for t in tries.values())}
                for v in list(_versions(conn, ws, name))[:CF.KEPT]]
    return {"versions": versions, "items": [{
        "id": r.id, "by": r.updated_by, "at": r.updated_at, **r.definition, "titles": {i: titles.get(i) for i in r.definition["inputs"].values() if isinstance(i, str) and i in ids},
        "tries": {v: {"right": t.right, "at": t.tried_at} for v, t in tries.get(r.id, {}).items()}} for r in rows]}


# --------------------------------------------------------------------------- trying one
def tried(conn: Connection, ws: str, name: str, cid: str, version: int | None, view: View) -> dict:
    """What this version gives now, and whether that is right."""
    _function(conn, ws, name)
    row, versions = _row(conn, ws, name, cid), _versions(conn, ws, name)
    at = max(versions) if version is None else version
    if at not in versions:
        raise ActionError(f"There is no version {at} of {name}", 404)
    case = Case.model_validate(row.definition)
    try:
        out = ASK.run(conn, ws, ASK.RunBody(code=versions[at], inputs=case.inputs), view, most=P.MAX_LIST)
        problem = out["problem"]
        right = problem is None and _right(P.read(versions[at], CF.ready(conn, ws)), case, out)
    except ActionError as exc:  # it took other inputs then, or a record is gone
        out, problem, right = {"value": None, "records": None, "model_looked": [], "of": 0}, str(exc), False
    return {"version": at, "right": right, "problem": problem, "of": row.updated_at, "value": out["value"],
            "records": out["records"] and out["records"][:ASK.MAX_SHOWN], "model_looked": out["model_looked"], "count": out["of"]}


def note(conn: Connection, ws: str, cid: str, out: dict) -> None:
    """Keep how it came out, unless the case was changed or deleted meanwhile."""
    this = (C.c.workspace_id == ws, C.c.id == cid)
    if not T.hold(conn, C, *this) or conn.execute(sa.select(C.c.updated_at).where(*this)).scalar() != out["of"]:
        return
    here = sa.and_(R.c.case_id == cid, R.c.version == out["version"])
    values = {"right": out["right"], "tried_at": T.now()}
    if not conn.execute(R.update().where(here).values(**values)).rowcount:
        conn.execute(R.insert().values(case_id=cid, version=out["version"], **values))
