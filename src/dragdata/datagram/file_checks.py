"""Checks on files that people upload, so that a bad new version does not replace a good one.

The checks themselves, and how they are judged, are those of ``source_checks``. This module says which files they are for:

* **By name.** The next version of a file has the same name, so that is what checks are kept under. A name can hold ``*``,
  as in ``invoices*.csv``, for a file that is new every month.
* **Before anything is read into the graph.** A held file changes nothing: the version before it stays in use, and stays
  the one that the next version replaces.
* **Only for a file that is not in use yet.** One that is loaded already and is read again only says what is broken.
  Holding it would not take its rows back.
"""
from __future__ import annotations

import re
from typing import Annotated, Any

import sqlalchemy as sa
from pydantic import StringConstraints
from sqlalchemy.engine import Connection

from . import db as T
from . import source_checks as K
from .config import Settings
from .extract import Extraction, Table, extract
from .pipeline import LOADED
from .storage import ObjectStore

F = T.file_checks
MAX_SETS = 100  # in one workspace
ANYWAY = "ingest_anyway"  # the kind of a job that loads a file although a check stops it


class FileChecks(K.Checks):
    files: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)] | None = None  # null: the file's own name


class NotForFile(ValueError):
    pass


def covers(files: str, filename: str) -> bool:
    """Only * is special. Capitals do not matter."""
    return re.fullmatch(".*".join(re.escape(p) for p in files.casefold().split("*")), filename.casefold(), re.DOTALL) is not None


def pulled(conn: Connection, ws: str, filename: str) -> bool:
    """Whether a source or a combined table makes the files of this name. Those have checks of their own."""
    s = T.data_sources.c
    return conn.execute(sa.select(s.id).where(s.workspace_id == ws, s.name == filename.rsplit(".", 1)[0]).limit(1)).first() is not None


def sets_for(conn: Connection, ws: str, filename: str) -> list[Any]:
    """Every set of checks that is for this file, the one that names it most closely first."""
    if pulled(conn, ws, filename):
        return []
    found = [r for r in conn.execute(sa.select(F).where(F.c.workspace_id == ws)).all() if covers(r.files, filename)]
    return sorted(found, key=lambda r: ("*" in r.files, -len(r.files), r.files, r.part or ""))


def part_of(tables: list[Table], t: Table) -> str | None:
    """How a table is found again in the next version: by its sheet, or as the only one, whatever the sheet is called."""
    return (t.part or t.name) if len(tables) > 1 else None


def set_of(conn: Connection, ws: str, filename: str, part: str | None) -> Any:
    return next((r for r in sets_for(conn, ws, filename) if r.part == part), None)


def _table(saved: Any, tables: list[Table]) -> Table | None:
    if saved.part is None:
        return max(tables, key=lambda t: len(t.rows), default=None)
    return next((t for t in tables if (t.part or t.name) == saved.part), None)


def _file(conn: Connection, ws: str, dataset_id: str) -> Any:
    """The uploaded file in use that holds this table, or None if checks cannot be set on it here."""
    d, f = T.datasets.c, T.files.c
    row = conn.execute(sa.select(f.filename, f.format, f.storage_key, d.source_part, d.name).join(T.files, f.id == d.file_id).where(
        d.workspace_id == ws, d.id == dataset_id, d.kind == "table", f.deleted_at.is_(None), f.status.in_(LOADED))).first()
    return None if row is None or not row.storage_key or pulled(conn, ws, row.filename) else row


def may_have(conn: Connection, ws: str, dataset_id: str) -> bool:
    return _file(conn, ws, dataset_id) is not None


def file_of(conn: Connection, ws: str, dataset_id: str) -> Any:
    found = _file(conn, ws, dataset_id)
    if found is None:
        raise NotForFile("Checks are for the table of an uploaded file that is in use. A source or combined table has its own")
    return found


def read(store: ObjectStore, settings: Settings, f: Any) -> tuple[str, str | None, Table]:
    tables = extract(f.format, store.read(f.storage_key, settings.max_file_bytes), f.filename, settings.max_rows_per_file).tables
    t = next((t for t in tables if (t.part or t.name) == f.source_part), None)
    if t is None:
        raise NotForFile("This table is no longer found in its file. Reprocess the file first")
    return f.filename, part_of(tables, t), t


def brief_of(conn: Connection, ws: str, dataset_id: str) -> dict | None:
    """The checks for this table in short, as next to a source."""
    f, d = _file(conn, ws, dataset_id), T.datasets.c
    tables = conn.execute(sa.select(sa.func.count()).select_from(T.datasets).where(d.kind == "table", d.file_id == sa.select(d.file_id).where(
        d.id == dataset_id).scalar_subquery())).scalar_one() if f else 0
    c = set_of(conn, ws, f.filename, f.source_part if tables > 1 else None) if f else None
    return {"count": len(c.checks), "broken": sum(not r["ok"] for r in c.results or []), "checked_at": c.checked_at} if c else None


def judge(conn: Connection, ws: str, filename: str, extraction: Extraction) -> list[tuple[Any, list[dict]]]:
    """What every set of checks for this file says of it. A table that is not there breaks all of its checks."""
    out = []
    for saved in sets_for(conn, ws, filename):
        t = _table(saved, extraction.tables)
        if t is None:
            why = f"The file has no table {saved.part!r}" if saved.part else "The file holds no table"
            results = [{"ok": False, "then": c["then"], "message": why, "broken": 0, "rows": []} for c in saved.checks]
        else:
            results = K.of_pull(saved, t)
        out.append((saved, results))
    return out


def _brief(c: dict, r: dict) -> str:
    """What is broken in words for everyone: the columns and how many rows, but not the values or the limit an owner set."""
    if not r["broken"]:
        if r["message"].startswith(("There is no column", "The file ")):
            return r["message"]
        if c["kind"] == "count":
            return "The number of rows is not as expected"
        return f"The dates in {c['column']} are not recent enough" if c["kind"] == "recent" else "A check cannot be done"
    rows = f"{r['broken']:,} {'row' if r['broken'] == 1 else 'rows'}"
    verb = "breaks" if r["broken"] == 1 else "break"
    return {"filled": f"{rows} without {c.get('column')}", "unique": f"{rows} with the same {' and '.join(c.get('columns', []))} as an earlier row",
            "one_of": f"{rows} with an unknown {c.get('column')}"}.get(c["kind"], f"{rows} that {verb} a rule")


def told(judged: list[tuple[Any, list[dict]]], then: str) -> str:
    said = [_brief(c, r) for saved, results in judged for c, r in zip(saved.checks, results) if not r["ok"] and r["then"] == then]
    return ". ".join(dict.fromkeys(said))


def remember(conn: Connection, judged: list[tuple[Any, list[dict]]]) -> None:
    """Keep what the last file gave, unless the checks were changed meanwhile."""
    for saved, results in judged:
        conn.execute(F.update().where(F.c.id == saved.id, F.c.version == saved.version).values(results=results, checked_at=T.now()))


def save(conn: Connection, ws: str, filename: str, part: str | None, body: FileChecks, kinds: dict) -> str:
    """Change the set that is for this table now, or make one. Without checks it is removed. Returns the names it is for."""
    files = body.files or filename
    if not covers(files, filename):
        raise NotForFile(f"{files} does not fit the name of this file, {filename}")
    if not files.replace("*", "").strip(" ."):
        raise NotForFile("Name the files more closely than that")
    now = set_of(conn, ws, filename, part)
    same = conn.execute(sa.select(F.c.id).where(F.c.workspace_id == ws, sa.func.lower(F.c.files) == files.lower(),
                                                F.c.part.is_(None) if part is None else F.c.part == part)).scalar()
    if same and (now is None or same != now.id):
        raise NotForFile(f"There are checks for {files} already. Open them from a file that they are for")
    if not body.checks:
        if now:
            conn.execute(F.delete().where(F.c.id == now.id))
        return files
    values = {"files": files, "part": part, "version": T.new_id("chk"), "checks": [c.model_dump(mode="json") for c in body.checks],
              "kinds": {n: k.model_dump(mode="json") for n, k in kinds.items()}, "results": None, "checked_at": None}
    if now:
        conn.execute(F.update().where(F.c.id == now.id).values(**values))
        return files
    if conn.execute(sa.select(sa.func.count()).select_from(F).where(F.c.workspace_id == ws)).scalar_one() >= MAX_SETS:
        raise NotForFile(f"At most {MAX_SETS} files can have checks. Use a name with * for files that are alike")
    conn.execute(F.insert().values(id=T.new_id("fck"), workspace_id=ws, **values))
    return files


def forget_unused(conn: Connection, ws: str) -> None:
    """Drop the checks that no file in use shows any more, because nobody could change them."""
    f = T.files.c
    names = conn.execute(sa.select(f.filename).where(f.workspace_id == ws, f.deleted_at.is_(None), f.status.in_(LOADED)).distinct()).scalars().all()
    for r in conn.execute(sa.select(F.c.id, F.c.files).where(F.c.workspace_id == ws)).all():
        if not any(covers(r.files, n) for n in names):
            conn.execute(F.delete().where(F.c.id == r.id))
