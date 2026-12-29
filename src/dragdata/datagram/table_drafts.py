"""Combined tables in a draft: how a table is made can be changed, tried and compared before any row of it is loaded.

A draft keeps only how a table is made. Whoever works in it gets the rows by making them again, from the tables as they are
now, and nothing is stored. A table that only the draft has, or that it makes in another way, can be read by the next one, so
a chain of them can be prepared together. The same goes for every table that follows from a function in code that the draft
changes. What the rows then do to objects and metrics is only known once they are loaded.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from difflib import SequenceMatcher
from typing import Any

import sqlalchemy as sa
from pydantic import BaseModel, Field
from sqlalchemy.engine import Connection

from . import code_functions as CF
from . import combine as X
from . import db as T
from . import small_python as SP
from . import sources as S
from .actions import ActionError
from .config import Settings

SAVE = "save_combined"
MAX_TABLES = 10  # compared at once; making each takes as long as its preview
SHOWN = 5  # rows that come and rows that go


class TableBody(BaseModel):
    """How a combined table is made. ``gives`` is what it gave when it went into the draft, so that others can be made from it."""
    name: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9][A-Za-z0-9 _-]*$")
    config: X.Tables
    every: X.Every = "change"
    gives: dict | None = None


def _source(conn: Connection, ws: str, sid: str) -> Any:
    s = T.data_sources.c
    row = conn.execute(sa.select(s.name, s.config, s.every).where(s.workspace_id == ws, s.id == sid)).first()
    if row is None or row.config["kind"] != "tables":
        raise ActionError("This combined table is not there any more", 404)
    return row


def now(conn: Connection, ws: str, at: str, body: Any) -> dict | None:
    if not at:
        return None  # a second one of the same name is refused when it is made
    row = _source(conn, ws, at)
    return {"name": row.name, "config": row.config, "every": row.every}


def save(conn: Connection, ws: str, at: str, body: TableBody, user: dict) -> str:
    """Make it like this from now on, starting as soon as this is kept. Returns the id of the table."""
    name = _source(conn, ws, at).name if at else body.name.strip()
    try:
        X.check(conn, ws, name, body.config, at or None)
        if not at:
            at = S.create(conn, None, ws, name, body.config, "", body.every, user)
    except S.SourceError as exc:
        raise ActionError(str(exc)) from exc
    CF.hold_for_rows(conn, ws, body.config.steps)
    conn.execute(T.data_sources.update().where(T.data_sources.c.id == at).values(config=body.config.model_dump(mode="json"), every=body.every))
    S.pull_now(conn, ws, at, accept_changes=True)  # the owner has seen what it gives
    return at


# --------------------------------------------------------------------------- making them as the draft would
def _all(conn: Connection, ws: str) -> dict[str, X.Tables]:
    """Every combined table, by the file it makes."""
    s = T.data_sources.c
    return {f"{r.name}.csv": X.Tables.model_validate(r.config) for r in conn.execute(
        sa.select(s.name, s.config).where(s.workspace_id == ws).order_by(s.created_at, s.id)) if r.config["kind"] == "tables"}


def _named(conn: Connection, ws: str, steps: Iterable[dict]) -> set[str]:
    """The files of the tables that the draft itself saves."""
    s = T.data_sources.c
    names = {r.id: r.name for r in conn.execute(sa.select(s.id, s.name).where(s.workspace_id == ws))}
    return {f"{names.get(x['at'], '') if x['at'] else x['body']['name'].strip()}.csv" for x in steps if x["op"] == SAVE}


def _touched(conn: Connection, ws: str, steps: list[dict]) -> dict[str, X.Tables]:
    """The tables whose rows can differ because of the draft: those it saves, those that call a function it changes, and
    those that are made from one of them. As ``conn`` has them, which is before the changes are made or after."""
    tables = _all(conn, ws)
    out = _named(conn, ws, steps) & tables.keys()
    if coded := {CF.CodeBody.model_validate(x["body"]).name for x in steps if x["op"] == "save_function"}:
        ready = CF.ready(conn, ws)
        for file, t in tables.items():
            called = CF._called_in(x.model_dump() for x in t.steps)
            if coded & called.union(*(SP.behind(ready[n], ready) for n in called if n in ready)):
                out.add(file)
    while more := {file for file, t in tables.items() if file not in out and any(r.file in out for r in t.reads())}:
        out |= more
    return {file: t for file, t in tables.items() if file in out}


def try_out(conn: Connection, settings: Settings, ws: str, t: X.Tables, steps: list[dict]) -> dict:
    """``combine.try_out`` with the tables as the draft would make them. ``conn`` has the changes of the draft."""
    return X.tried(conn, settings, ws, t, _touched(conn, ws, steps))


def drafted(conn: Connection, draft: str) -> list[dict]:
    """The changes of a draft, whose id was checked when ``conn`` was opened with them."""
    return conn.execute(sa.select(T.review_tasks.c.payload).where(T.review_tasks.c.id == draft)).scalar_one()["steps"]


def given(seen: dict) -> dict:
    """What a table that was tried gives, for ``TableBody.gives``."""
    return {"rows": seen["after"], "columns": seen["columns"]}


def listed(conn: Connection, ws: str, steps: list[dict]) -> list[dict]:
    """The combined tables with what the draft makes of them. ``drafted``: whether it saves them, or changes what they are made from."""
    s = T.data_sources.c
    saved, touched = _named(conn, ws, steps), _touched(conn, ws, steps)
    return [{"id": r.id, "name": r.name, "config": r.config, "every": r.every,
             "drafted": "saved" if (file := f"{r.name}.csv") in saved else "follows" if file in touched else None}
            for r in conn.execute(sa.select(s.id, s.name, s.config, s.every).where(s.workspace_id == ws).order_by(s.name)) if r.config["kind"] == "tables"]


def choices(conn: Connection, ws: str, steps: list[dict]) -> list[dict]:
    """The tables that can be combined, with those of the draft."""
    out = {(t["file"], t["part"]): t for t in X.choices(conn, ws)}
    for file, x in ((file, x) for x in steps if x["op"] == SAVE and x["body"].get("gives") for file in _named(conn, ws, [x])):
        at = next((k for k in out if k[0] == file), (file, ""))
        out[at] = {"file": file, "part": at[1], "name": file[:-4], **x["body"]["gives"]}
    return list(out.values())


class Compared:
    """The rows of each table that the draft touches, made before its changes and after them from the same tables."""

    def __init__(self, conn: Connection, ws: str, settings: Settings, steps: list[dict]):
        self.conn, self.ws, self.settings, self.steps = conn, ws, settings, steps
        self.before = self._made()

    def _made(self) -> dict[str, X.Combined | str]:
        """Each table, or why it cannot be made."""
        touched = _touched(self.conn, self.ws, self.steps)
        out: dict[str, X.Combined | str] = {}
        with X.alone():
            read = X._Reader(self.conn, self.ws, touched, self.settings.max_rows_per_file)
            for file in [*touched][:MAX_TABLES]:
                try:
                    out[file] = read.made(file)
                except X.CombineError as exc:
                    out[file] = str(exc)
                except X.NotYet:
                    out[file] = X.LOADING
        return out

    def result(self) -> list[dict]:
        after = self._made()
        return [{"name": file[:-4], **_differ(self.before.get(file), new)} for file, new in after.items()]


def _differ(old: X.Combined | str | None, new: X.Combined | str) -> dict:
    if isinstance(new, str):
        return {"problem": new}
    if isinstance(old, str):
        old = None  # it could not be made so far, so everything is new
    names = new.out.columns
    was = old.out.columns if old else []
    both = [n for n in names if n in was] if old else names
    a, b = ([tuple(r.get(n, "") for n in both) for r in c.out.rows] if c else [] for c in (old, new))
    come, go = Counter(b) - Counter(a), Counter(a) - Counter(b)
    first = _first(new.out.rows, b, come)
    return {"problem": None, "new": old is None, "before": len(a), "after": len(b), "come": come.total(), "go": go.total(),
            "columns_added": [n for n in names if n not in was] if old else [], "columns_gone": [n for n in was if n not in names],
            "columns": names, "rows": [[r.get(n, "")[:200] for n in names] for r in first or new.out.rows[:SHOWN]], "all": not first,
            "gone_columns": was, "gone": [[r.get(n, "")[:200] for n in was] for r in _first(old.out.rows, a, go)] if old else []}


def _first(rows: list[dict], keys: list[tuple], wanted: Counter) -> list[dict]:
    """The first few rows of those that only one side has."""
    left, out = Counter(wanted), []
    for r, k in zip(rows, keys, strict=True):
        if len(out) == SHOWN:
            break
        if left[k] > 0:
            left[k] -= 1
            out.append(r)
    return out


# --------------------------------------------------------------------------- in words
def _ref(r: dict) -> str:
    return r["file"] + (f", {r['part']}" if r.get("part") and not r["file"].startswith(f"{r['part']}.") else "")


def _step(s: dict) -> str:
    op = s["op"]
    if op == "join":
        on = " and ".join(f"{o['left']} is {'nearly ' if o.get('nearly') else ''}{o['right']}" for o in s["on"])
        keep = {"all": "every row", "matched": "rows with a match", "unmatched": "rows without a match"}[s.get("keep", "all")]
        take = f", with {', '.join(s['take'])}" if s.get("take") else ""
        also = "".join((f" named {s['prefix'].strip()}" if s.get("prefix") else "", ", also several times" if s.get("several") else "", f", said in {s['how']}" if s.get("how") else ""))
        return f"Join {_ref(s['table'])} where {on}, {keep}{take}{also}"
    if op == "append":
        return f"Add the rows of {_ref(s['table'])}"
    if op == "group":
        totals = ", ".join(f"{t['column']} ({t['how']}{' of ' + t['of'] if t.get('of') else ''})" for t in s["totals"])
        return f"Totals {'for each ' + ', '.join(s['by']) if s.get('by') else 'of everything'}: {totals}"
    if op == "code":
        return f"Code over {', '.join(map(_ref, s.get('tables') or [])) or 'these rows'}:\n{s['code'].strip()}"
    if op == "replace":
        return f"Replace in {s['column']}: " + ", ".join(f"{a} by {b or 'nothing'}" for a, b in s["changes"].items())
    said = {"keep": "Keep rows where {formula}", "calculate": "{column} = {formula}", "fill": "Fill {column} with {value}", "rename": "Rename {column} to {to}"}
    if op in said:
        return said[op].format(**s)
    names = ", ".join(s.get("columns") or []) or "all columns"
    return {"tidy": f"Tidy the spaces of {names}", "drop": f"Drop {names}", "unique": f"One row for each {names}"}[op]


_WHEN = {"change": "When a table changes", "hour": "Every hour", "day": "Every day", "week": "Every week"}


def words(at: str, body: TableBody, was: dict | None) -> tuple[str, list[list[str]]]:
    """What the change is called, and how the table is made now and with it."""
    def said(config: dict | None) -> list[str]:
        return [f"Start with {_ref(config['table'])}", *map(_step, config["steps"])] if config else []
    old, new = said(was["config"] if was else None), said(body.config.model_dump(mode="json"))
    rows = []
    for kind, a, a_end, b, b_end in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        for i in range(max(a_end - a, b_end - b) if kind != "equal" else 0):  # a step that is only further down now is no change
            there = b + i < b_end
            at_step = f"Step {b + i if there else a + i}" + ("" if there else " until now")
            rows.append([at_step.replace("Step 0", "First"), old[a + i] if a + i < a_end else "", new[b + i] if there else ""])
    if (when := _WHEN.get(body.every or "", "Only by hand")) != (before := _WHEN.get(was["every"] or "", "Only by hand") if was else ""):
        rows.append(["Made again", before, when])
    return f"{'Change' if at else 'Add'} combined table {was['name'] if was else body.name.strip()}", rows
