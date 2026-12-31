"""Queries that a team saved under a name, with inputs to fill in each time.

A query names an input with a colon, such as ``:since``. The value is handed to SQLite next to the query and never put
into its text, so nothing that is filled in can change what the query does. One stores the text and never a result: each
person or agent who runs it gets what they may see that day, and it is not listed for someone from whom it uses
something that is hidden.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from typing import Any, Literal

import sqlalchemy as sa
from pydantic import Field, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import sql as Q
from .actions import ActionError, Scalar, _number, _Strict
from .formulas import _lock as lock_types
from .visibility import EVERYTHING, View

S = T.saved_queries
MAX_PER_WORKSPACE, MAX_INPUTS = 100, 10


class Input(_Strict):
    name: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,39}$")
    type: Literal["text", "number", "date", "yesno"] = "text"
    default: Scalar | None = None  # without one it has to be filled in


class Saved(_Strict):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    query: str = Field(min_length=1, max_length=Q.MAX_QUERY)
    inputs: list[Input] = Field(default_factory=list, max_length=50)
    replaces: str | None = Field(default=None, max_length=40)  # the ``version`` of the one with this name, as it was listed

    @model_validator(mode="after")
    def _shape(self) -> Saved:
        self.name, self.description = " ".join(self.name.split()), self.description.strip()
        if not self.name:
            raise ValueError("give it a name")
        if len({i.name for i in self.inputs}) < len(self.inputs):
            raise ValueError("an input is listed twice")
        return self


class Filled(_Strict):
    inputs: dict[str, Scalar] = Field(default_factory=dict, max_length=50)


# --------------------------------------------------------------------------- the inputs
def _value(i: Input, v: Scalar) -> Scalar:
    """The value as its kind, or a clear no: text that is compared with a number is never what was meant."""
    if i.type == "number":
        n = _number(v)
        if n is None or len(str(int(abs(n)))) > Q.DIGITS:
            raise ActionError(f":{i.name} has to be a number of at most {Q.DIGITS} digits")
        return float(n)
    if i.type == "yesno":
        if not isinstance(v, bool):
            raise ActionError(f":{i.name} has to be yes or no")
        return v
    if isinstance(v, bool) or (i.type == "text" and isinstance(v, float)):
        raise ActionError(f":{i.name} has to be a {i.type}")
    if i.type == "date":
        try:
            return date.fromisoformat(str(v)).isoformat()
        except ValueError as exc:
            raise ActionError(f":{i.name} has to be a day, such as 2026-12-24") from exc
    return str(v)


def values(inputs: list[Input], given: dict[str, Scalar]) -> dict[str, Scalar]:
    if unknown := given.keys() - {i.name for i in inputs}:
        raise ActionError(f"This query has no input {min(unknown)}. It has: {', '.join(i.name for i in inputs) or 'none'}")
    # An empty text is the same as not filled in, as it is on the page.
    filled = {i.name: next((v for v in (given.get(i.name), i.default) if v not in (None, "")), None) for i in inputs}
    if left := [n for n, v in filled.items() if v is None]:
        raise ActionError(f"Give a value for {', '.join(':' + n for n in left)}")
    return {i.name: _value(i, v) for i in inputs if (v := filled[i.name]) is not None}


# --------------------------------------------------------------------------- the list
def _rows(conn: Connection, ws: str) -> list[Any]:
    return list(conn.execute(sa.select(S).where(S.c.workspace_id == ws).order_by(sa.func.lower(S.c.name), S.c.id)))


def _version(r: Any) -> str:
    """Tells this one, as it is now, from any other: also from a later one that was given the same name."""
    return hashlib.sha256(json.dumps([r.id, r.name, r.definition], sort_keys=True).encode()).hexdigest()[:32]


def listed(conn: Connection, ws: str, view: View, editor: bool = True, only: tuple[Literal["id", "name"], str] | None = None) -> list[dict]:
    """The ones this reader may run. One that no longer works is listed for an editor from whom nothing is hidden, who can
    put it right. For others it cannot be told from one that uses something hidden."""
    out: list[dict] = []
    rows = [r for r in _rows(conn, ws) if only is None or getattr(r, only[0]).casefold() == only[1].casefold()]
    if not rows:
        return out
    with Q.Sandbox(Q.tables(conn, ws, view)) as box:
        for r in rows:
            problem = None
            try:
                box.reads(r.definition["query"])
            except ActionError as exc:
                if view or not editor:
                    continue
                problem = str(exc)
            out.append({"id": r.id, "name": r.name, "by": r.updated_by, "at": r.updated_at, "problem": problem, "version": _version(r), **r.definition})
    return out


def found(conn: Connection, ws: str, view: View, qid: str, by: Literal["id", "name"] = "id") -> dict:
    """The one with this id or name, if this reader may run it."""
    have = listed(conn, ws, view, editor=False, only=(by, qid))
    if not have:
        raise ActionError("There is no such saved query", 404)
    return have[0]


def question(conn: Connection, ws: str, view: View, qid: str, given: dict[str, Scalar], by: Literal["id", "name"] = "id",
             seconds: float | None = None) -> Q.Question:
    s = found(conn, ws, view, qid, by)
    out = Q.Question(conn, ws, s["query"], view, values([Input(**i) for i in s["inputs"]], given), seconds)
    out.name = s["name"]
    return out


# --------------------------------------------------------------------------- saving
def _lock(conn: Connection, ws: str) -> None:
    """Saving, deleting and renaming wait for each other, also before the first one is saved."""
    if conn.dialect.name == "postgresql":  # SQLite has one writer at a time
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(7265201, hashtext(:ws))"), {"ws": ws})


def _only_an_owner(conn: Connection, ws: str, qid: str, owner: bool) -> None:
    """An action does what an owner decided, so an editor cannot change that by changing a query it uses."""
    a = T.action_types.c
    if not owner and any(qid == k.get("query") for d in conn.execute(sa.select(a.definition).where(
            a.workspace_id == ws, a.status == "active")).scalars() for k in d.get("lookups", ())):
        raise ActionError("An action uses this query, so only an owner can change or delete it", 403)
    from .proposals import reviewed  # it builds on this module
    if not owner and reviewed(conn, ws) and Q.M.asking(conn, ws, qid):
        raise ActionError("A metric or rule uses this query, and an owner approves changes to those here, so only an owner can change it", 403)


def save(conn: Connection, ws: str, body: Saved, view: View, user: dict, owner: bool = False) -> str:
    with Q.Sandbox(Q.tables(conn, ws, view)) as box:
        about = [box.known[n].about for n in box.reads(body.query)[0]]
    lock_types(conn, ws, {i for a in about if a for i in a.type_ids})  # first, as a rename does
    _lock(conn, ws)
    with Q.Sandbox(Q.tables(conn, ws, view)) as box:
        _, asks = box.reads(body.query)  # again, as a name can have changed until now
    if len(asks) > MAX_INPUTS:
        raise ActionError(f"A query can have {MAX_INPUTS} inputs")
    told = {i.name: i for i in body.inputs}
    inputs = [told.get(n) or Input(name=n) for n in asks]
    for i in inputs:
        i.default = None if i.default in (None, "") else _value(i, i.default)
    have = conn.execute(sa.select(S.c.id, S.c.name).where(S.c.workspace_id == ws)).all()
    same = next((r.id for r in have if r.name.casefold() == body.name.casefold()), None)
    row = {"name": body.name, "updated_by": user["email"], "updated_at": T.now(),
           "definition": {"description": body.description, "query": body.query, "inputs": [i.model_dump(mode="json") for i in inputs]}}
    if same:
        now = next((s for s in listed(conn, ws, view) if s["id"] == same), None)
        if not body.replaces or now is None:  # nobody replaces what they may not see
            raise ActionError(f"There is already one called {body.name}", 409)
        if now["version"] != body.replaces:
            raise ActionError(f"Someone changed {now['name']} since you opened this page. Look at it under Saved first", 409)
        _only_an_owner(conn, ws, same, owner)
        conn.execute(S.update().where(S.c.id == same).values(**row))
        return same
    if len(have) >= MAX_PER_WORKSPACE:
        raise ActionError(f"A workspace can keep {MAX_PER_WORKSPACE} of them. Delete one first", 409)
    qid = T.new_id("sq")
    conn.execute(S.insert().values(id=qid, workspace_id=ws, created_at=T.now(), **row))
    return qid


def delete(conn: Connection, ws: str, qid: str, view: View, owner: bool = False) -> str:
    _lock(conn, ws)
    gone = next((s for s in listed(conn, ws, view) if s["id"] == qid), None)
    if gone is None:
        raise ActionError("It is not there any more", 404)
    _only_an_owner(conn, ws, qid, owner)
    if users := Q.M.asking(conn, ws, qid):
        raise ActionError(f"{users[0]} uses this query. Change or delete that one first", 409)
    conn.execute(S.delete().where(S.c.workspace_id == ws, S.c.id == qid))
    return gone["name"]


# --------------------------------------------------------------------------- when something it uses changes
# What the pattern of sql.py passes over, or a name. Groups: a name in double quotes, backquotes or brackets, or a plain one.
_NAME = re.compile(r"""'(?:[^']|'')*'|--[^\n]*|/\*.*?(?:\*/|\Z)|[:@$][A-Za-z0-9_]+|\d[A-Za-z0-9_.]*|"((?:[^"]|"")*)"|`((?:[^`]|``)*)`|\[([^\]]*)\]|([^\W\d][\w$]*)""", re.S)


def _names(query: str) -> list[tuple[re.Match, str]]:
    return [(m, m[m.lastindex]) for m in _NAME.finditer(query) if m.lastindex]


def _with(query: str, at: list[re.Match], new: str) -> str:
    for m in reversed(at):
        query = query[:m.start()] + Q.written(new) + query[m.end():]
    return query


def _props(box: Q.Sandbox, reads: dict[str, set[str]] | None) -> dict[str, set[str]]:
    """What a query reads, by property: the name of a column can move when another property gets a new name."""
    return {n: {next((c.prop or c.name for c in box.known[n].columns if c.name == name), "") for name in names}
            for n, names in (reads or {}).items()}


def _follow(before: Q.Sandbox, after: Q.Sandbox, probe: Q.Sandbox, query: str, table: str, old: str, new: str, want: dict[str, set[str]]) -> str | None:
    """``query`` with the new name of the column, or None when it is not certain which names in it are meant."""
    named = _names(query)
    here = [m for m, n in named if n.casefold() == old.casefold()]
    if any(n.casefold() == new.casefold() for m, n in named if m[0].upper() not in Q._WORDS):
        return None  # for something else: another table, or a name that the query made
    reads, _ = before.reads(query)
    if any(n != table and old.casefold() in {c.name.casefold() for c in before.known[n].columns} for n in reads):
        # Another table has a column of this name too. ``i.amount`` says which one it is, and ``amount`` alone does not.
        if any(not query[:m.start()].rstrip().endswith(".") for m in here):
            return None
        here = [m for m in here if _reads(probe, _with(query, [m], PROBE)) is not None]
    out = _with(query, here, new)
    return out if _props(after, _reads(after, out)) == want else None


PROBE = "a_name_that_only_one_table_has"


def _reads(box: Q.Sandbox, query: str) -> dict[str, set[str]] | None:
    try:
        return box.reads(query)[0]
    except ActionError:
        return None


def renamed(conn: Connection, ws: str, type_id: str, old: str, new: str) -> list[str]:
    """Follow a property that has got a new name. Says how many changed, and how many a person has to look at, but not
    which, since the history is open to every member."""
    _lock(conn, ws)
    rows = _rows(conn, ws)
    now = Q.tables(conn, ws, EVERYTHING) if rows else []
    mine = next((t for t in now if t.id == type_id), None)
    if mine is None:
        return []

    def having(*names: str) -> Q.Sandbox:
        return Q.Sandbox([t if t is not mine else Q.Table(t.name, t.kind, t.id, Q.columns(t.kind, [
            (n, c.type, c.formula) for c in t.columns if c.prop for n in (names if c.prop == new else [c.prop])])) for t in now])
    changed = left = 0
    with having(old) as before, having(new) as after, having(old, PROBE) as probe:
        # The columns are not always called like the property: ``rowid`` is SQLite's own, so there it is ``rowid_2``.
        was, is_ = (next(c.name for c in box.known[mine.name].columns if c.prop == p) for box, p in ((before, old), (after, new)))
        for r in rows:
            query = r.definition["query"]
            reads = _props(before, _reads(before, query))
            if old not in reads.get(mine.name, ()):  # broken already, or about something else
                continue
            want = {n: {new if (n, p) == (mine.name, old) else p for p in props} for n, props in reads.items()}
            if _props(after, _reads(after, query)) == want:  # SELECT *
                continue
            if (text := _follow(before, after, probe, query, mine.name, was, is_, want)) is None or len(text) > Q.MAX_QUERY:
                left += 1
                continue
            conn.execute(S.update().where(S.c.id == r.id).values(definition={**r.definition, "query": text}))
            changed += 1
    return [*([f"{changed} saved quer{'y' if changed == 1 else 'ies'}"] if changed else []),
            *([f"{left} saved quer{'y needs' if left == 1 else 'ies need'} the new name written in by a person"] if left else [])]


def behind(box: Q.Sandbox, reads: dict[str, set[str]]) -> set[tuple[str, str]]:
    """Every (type, property) whose values can be told from an answer, also through formulas and interfaces."""
    out: set[tuple[str, str]] = set()
    for name, columns in reads.items():
        if (about := box.known[name].about) is None:
            continue
        for p in (c.prop for c in box.known[name].columns if c.prop and c.name in columns):
            for b in about.behind(p):
                out |= {(tid, own) for tid, m in about.maps.items() if (own := b if m is None else m.get(b))}
            out |= {(tid, far) for tid, far in about.linked_behind(p) if far}
    return out


def types(box: Q.Sandbox, reads: dict[str, set[str]]) -> set[str | None]:
    """The types of record that an answer comes from, also when only their names, or how many there are, was asked for. None for a table of
    links, as it does not say here what it joins."""
    out: set[str | None] = set()
    for name, columns in reads.items():
        if (about := box.known[name].about) is None:
            out.add(None)
            continue
        out |= set(about.maps) | {tid for c in box.known[name].columns if c.prop and c.name in columns for tid, _ in about.linked_behind(c.prop)}
    return out


def uses(conn: Connection, ws: str) -> list[dict]:
    """The types and links each one reads, with the properties."""
    rows = _rows(conn, ws)
    out: list[dict] = []
    if not rows:
        return out
    with Q.Sandbox(Q.tables(conn, ws, EVERYTHING)) as box:
        for r in rows:
            reads: list[tuple[str, str | None]] = []
            for name, columns in (_reads(box, r.definition["query"]) or {}).items():
                t = box.known[name]
                reads += [(t.id, None), *((t.id, c.prop) for c in t.columns if c.prop and c.name in columns)]
            out.append({"id": r.id, "name": r.name, "reads": reads})
    return out
