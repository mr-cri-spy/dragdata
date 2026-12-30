"""Explorations that a team saved under a name.

One stores the steps, filters, comparison, charts and columns of an Explore page, and never a result. Each reader who opens
it gets what they may see that day. One that filters by a property hidden from a reader is not listed for them, since
a filter tells what values there are.
"""
from __future__ import annotations

from typing import Any

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import explore as E
from .actions import ActionError, _Strict
from .formulas import _lock as lock_types
from .visibility import View

X = T.explorations
MAX_PER_WORKSPACE = 200


class Saved(_Strict):
    name: str = Field(min_length=1, max_length=80)
    explored: E.Exploration
    replace: bool = False  # the one that has this name

    @model_validator(mode="after")
    def _shape(self) -> Saved:
        self.name = " ".join(self.name.split())
        if not self.name:
            raise ValueError("give it a name")
        return self


def _steps(conn: Connection, ws: str, x: E.Exploration) -> list[E.Step]:
    """Its steps, and what it asks of the records in between, as if that were a step too."""
    out = []
    for s in [*x.steps, *(x.against or [])]:
        out.append(s)
        if (s.link or "").startswith("dl_"):
            try:
                out.append(E.between(conn, ws, s)[1])
            except ActionError:  # it was deleted; ``listed`` says so
                pass
    return out


def _shown_names(x: E.Exploration) -> set[str]:
    return {*(x.columns or []), *(x.charts or []), *([x.sort] if x.sort else [])}


def listed(conn: Connection, ws: str, view: View, editor: bool = True) -> list[dict]:
    """The ones this reader may open. One that no longer works is listed for an editor from whom nothing is hidden, who can
    delete it. Whether it filtered by something hidden from the reader cannot always be told any more."""
    out = []
    for r in conn.execute(sa.select(X).where(X.c.workspace_id == ws).order_by(sa.func.lower(X.c.name), X.c.id)):
        x = E.Exploration.model_validate(r.definition)
        problem = any(b.object_type_id.startswith("if_") and not E.leads(conn, ws, s, b.object_type_id)
                      for steps in (x.steps, x.against or []) for b, s in zip(steps, steps[1:]))
        for s in () if problem else _steps(conn, ws, x):
            try:
                about = E._about(conn, ws, s, view)[1]
                if (s.link or "").startswith("dl_"):
                    E.between(conn, ws, s)
            except ActionError:
                problem = True
                break
            else:
                last = about if s is x.steps[-1] else None
                if last:  # the columns and charts are about this type; those hidden from this reader are not even named
                    x = _without(x, {p for p in _shown_names(x) if last.hides(view, p)})
        if problem and (view or not editor):
            continue
        out.append({"id": r.id, "name": r.name, "by": r.updated_by, "at": r.updated_at,
                    "problem": "It uses something that is no longer there" if problem else None,
                    "explored": None if problem else x.model_dump(mode="json", exclude={"page", "size"})})
    return out


def _without(x: E.Exploration, names: set[str]) -> E.Exploration:
    return x.model_copy(update={
        "columns": x.columns and [c for c in x.columns if c not in names], "charts": x.charts and [c for c in x.charts if c not in names],
        "sort": None if x.sort in names else x.sort}) if names else x


def _lock(conn: Connection, ws: str) -> None:
    """Saving, deleting and renaming wait for each other, also before the first one is saved. What was there before must be
    read again after this. Not a lock on the workspace, which others take before the object types and these take after them."""
    if conn.dialect.name == "postgresql":  # SQLite has one writer at a time
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(7265200, hashtext(:ws))"), {"ws": ws})


def save(conn: Connection, ws: str, body: Saved, view: View, user: dict) -> str:
    x = body.explored
    lock_types(conn, ws, {s.object_type_id for s in _steps(conn, ws, x)})  # first, as a rename does
    _lock(conn, ws)
    E.run(conn, ws, x.model_copy(update={"page": 0, "size": 1}), view)  # refuses one that cannot be opened
    have = conn.execute(sa.select(X.c.id, X.c.name).where(X.c.workspace_id == ws)).all()
    same = next((r.id for r in have if r.name.casefold() == body.name.casefold()), None)
    values: dict[str, Any] = {"name": body.name, "definition": x.model_dump(mode="json", exclude={"page", "size"}),
                              "updated_by": user["email"], "updated_at": T.now()}
    if same:
        if not body.replace or not any(s["id"] == same for s in listed(conn, ws, view)):  # nobody replaces what they may not see
            raise ActionError(f"There is already one called {body.name}", 409)
        conn.execute(X.update().where(X.c.id == same).values(**values))
        return same
    if len(have) >= MAX_PER_WORKSPACE:
        raise ActionError(f"A workspace can keep {MAX_PER_WORKSPACE} of them. Delete one first", 409)
    xid = T.new_id("ex")
    conn.execute(X.insert().values(id=xid, workspace_id=ws, created_at=T.now(), **values))
    return xid


def delete(conn: Connection, ws: str, xid: str, view: View) -> str:
    _lock(conn, ws)
    found = next((s for s in listed(conn, ws, view) if s["id"] == xid), None)
    if found is None:
        raise ActionError("It is not there any more", 404)
    conn.execute(X.delete().where(X.c.workspace_id == ws, X.c.id == xid))
    return found["name"]


# --------------------------------------------------------------------------- when something it uses changes
def renamed(conn: Connection, ws: str, type_id: str, old: str, new: str) -> list[str]:
    """Follow a property that got a new name. Says how many changed, and not which, since the history is open to every member."""
    changed = 0
    _lock(conn, ws)
    for r in conn.execute(sa.select(X).where(X.c.workspace_id == ws).order_by(X.c.name)).all():
        x = E.Exploration.model_validate(r.definition)
        before = x.model_dump(mode="json")
        for s in _steps(conn, ws, x):
            if s.object_type_id == type_id:
                for c in s.conditions:
                    c.property = new if c.property == old else c.property
        if x.steps[-1].object_type_id == type_id:
            x.columns, x.charts = ([new if n == old else n for n in names] if names else names for names in (x.columns, x.charts))
            x.sort = new if x.sort == old else x.sort
        if x.model_dump(mode="json") != before:
            conn.execute(X.update().where(X.c.id == r.id).values(definition=x.model_dump(mode="json", exclude={"page", "size"})))
            changed += 1
    return [f"{changed} saved exploration{'' if changed == 1 else 's'}"] if changed else []


def uses(conn: Connection, ws: str) -> list[dict]:
    """Which types each one goes through, with the properties it filters by or shows. ``steps`` can count links."""
    out = []
    for r in conn.execute(sa.select(X).where(X.c.workspace_id == ws).order_by(sa.func.lower(X.c.name), X.c.id)):
        x = E.Exploration.model_validate(r.definition)
        reads: list[tuple[str, str | None, str]] = [(s.object_type_id, None, "goes through these objects") for s in _steps(conn, ws, x)]
        reads += [(s.object_type_id, c.property, "filters by it") for s in _steps(conn, ws, x) for c in s.conditions if c.property]
        reads += [(x.steps[-1].object_type_id, p, "shows it") for p in sorted(_shown_names(x))]
        out.append({"id": r.id, "name": r.name, "reads": reads, "steps": _steps(conn, ws, x)})
    return out
