"""How the rows of a source are read: cleaning steps, and reading only what changed.

* **Still one whole file.** A pull of changes takes the file of the last pull, puts the changed rows in and writes a new
  whole file. So lineage, checks and "is this pull suspicious" work as they do for any pull.
* **Two columns are needed** from the owner: one that changes when a row does, and one that tells rows apart.
* **Deleted rows are noticed.** Every pull also reads the column that tells rows apart. A row whose key is gone leaves the
  file. More unknown keys than before mean that a row was added with an old date, and everything is read again.
* **Everything is read again** once a week too, and whenever the columns, the steps or the last file are not as they were.
"""
from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import sqlalchemy as sa
from psycopg import sql
from pydantic import Field, TypeAdapter, model_validator
from sqlalchemy.engine import Connection, Engine

from . import cleaning as C
from . import db as T
from . import profiling as P
from . import sources as S
from .actions import _Strict
from .cleaning import CleaningError
from .config import Settings
from .storage import ObjectStore

WHOLE_EVERY = timedelta(days=7)
SAMPLE = 1000
# Type of a column that can say when a row changed -> its name, what is read twice, and the latest moment believed.
# Rows can be saved with a time from before their transaction ended, so a little more than what is new is read. A time
# without a zone can be up to 12 hours behind UTC, and a date in the future must not hide what changes until then.
_MARKS = {
    1184: ("timestamptz", "interval '1 hour'", "now()"), 1114: ("timestamp", "interval '1 hour'", "now()::timestamp - interval '12 hours'"),
    1082: ("date", "1", "current_date - 1"), 20: ("bigint", "1000", None), 23: ("bigint", "1000", None),
    21: ("bigint", "1000", None), 1700: ("numeric", "1000", None)}
_KINDS = {**dict.fromkeys((20, 21, 23, 700, 701, 1700), "number"), **dict.fromkeys((1082, 1114, 1184), "date"), 16: "yes or no"}


class Reading(_Strict):
    steps: list[C.Step] = Field(default_factory=list, max_length=C.MAX_STEPS)
    changed_by: str = Field(default="", max_length=63)  # a time or a number that goes up when a row changes
    key: str = Field(default="", max_length=63)  # different for every row

    @model_validator(mode="after")
    def _both(self) -> Reading:
        if bool(self.changed_by) != bool(self.key):
            raise ValueError("To read only changes, choose both the column that changes and the one that tells rows apart")
        return self


Reader = Callable[[S.Postgres | S.WebFile, str, Settings], tuple[bytes, str]]


@dataclass
class Got:
    body: bytes
    fmt: str
    message: str = ""
    version: str = ""  # of the reading; empty when the source has none
    mark: str | None = None
    columns: list[str] = field(default_factory=list)
    left_out: int = 0
    whole: bool = True


@dataclass
class Changes:
    names: list[str]
    rows: list[list[str]]
    keys: set[str]  # of every row there is now
    mark: str | None


# --------------------------------------------------------------------------- reading
def read_changes(c: S.Postgres, password: str, settings: Settings, reading: Reading, since: str | None) -> Changes:
    """The rows changed since the mark (or all), every key, and the next mark: all as they were at one moment."""
    source, by, key = sql.Identifier(c.db_schema, c.table), sql.Identifier(reading.changed_by), reading.key
    limits = settings.max_rows_per_file, settings.max_file_bytes
    with S._reading(c, password) as conn:
        names, types = S.columns_of(conn, c)
        _check_columns(c, reading, names, types)
        kind, twice, latest = _MARKS[types[reading.changed_by]]
        top = sql.SQL("max({})").format(by)
        if latest:
            top = sql.SQL("LEAST({}, {})").format(top, sql.SQL(latest))
        found = conn.execute(sql.SQL("SELECT {}::text FROM {}").format(top, source)).fetchone()
        where: sql.Composable = sql.SQL("")
        if since is not None:
            where = sql.SQL("WHERE {0} >= %s::{1} - {2} OR {0} IS NULL").format(by, sql.SQL(kind), sql.SQL(twice))
        rows = S.rows_of(conn, c, names, *limits, where=where, values=(since,) if since is not None else ())
        keys = [r[0] for r in S.rows_of(conn, c, [key], *limits)] if since is not None else [r[names.index(key)] for r in rows]
    if any(not k.strip() for k in keys):
        raise S.SourceError(f"{key} is empty in some rows, so it cannot tell rows apart")
    if len(set(keys)) < len(keys):
        raise S.SourceError(f"{key} is the same in several rows, so it cannot tell rows apart")
    return Changes(names, rows, set(keys), found[0] if found else None)


def _check_columns(c: S.Postgres, reading: Reading, names: list[str], types: dict[str, int]) -> None:
    if reading.changed_by not in types:
        raise S.SourceError(f"{c.table} has no column {reading.changed_by!r}")
    if types[reading.changed_by] not in _MARKS:
        raise S.SourceError(f"{reading.changed_by} is not a time or a whole number, so it cannot say what changed")
    if reading.key not in names:
        raise S.SourceError(f"The column {reading.key!r} is not among those that are read")


def _dicts(names: list[str], rows: list[list[str]]) -> list[C.Row]:
    return [dict(zip(names, r)) for r in rows]


def _whole_file(settings: Settings, columns: list[str], rows: list[C.Row]) -> bytes:
    if len(rows) > settings.max_rows_per_file:
        raise S.SourceError(f"There are more than {settings.max_rows_per_file:,} rows")
    body = S.as_csv(columns, [[r.get(n, "") for n in columns] for r in rows])
    if len(body) > settings.max_file_bytes:
        raise S.SourceError(f"The rows are larger than {settings.max_file_bytes // (1024 * 1024)} MB")
    return body


def _text(value: Any) -> str:
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False) if isinstance(value, (bool, dict, list)) else str(value)


def _table(c: S.Postgres | S.WebFile, secret: str, settings: Settings, reader: Reader) -> tuple[list[str], list[C.Row]]:
    body, fmt = reader(c, secret, settings)
    t = S._table(body, fmt, settings)
    return t.columns, [{n: _text(r.get(n)) for n in t.columns} for r in t.rows]


def obtain(engine: Engine, store: ObjectStore, settings: Settings, src, c: S.Postgres | S.WebFile, secret: str, reader: Reader) -> Got:
    """The file of this pull."""
    x = T.source_readings
    with engine.begin() as conn:
        row = conn.execute(sa.select(x).where(x.c.source_id == src["id"])).mappings().first()
        if row is None:
            return Got(*reader(c, secret, settings))
        file = S.in_use(conn, src, f"{src['name']}.csv")
    reading = Reading.model_validate(row["reading"])
    kinds = TypeAdapter(dict[str, C.Kind]).validate_python(row["kinds"])
    if not (isinstance(c, S.Postgres) and reading.key):
        names, rows = _table(c, secret, settings, reader)
        done = C.clean(names, rows, reading.steps, kinds)
        return Got(_whole_file(settings, done.columns, done.rows), "csv", done.said(), row["version"], columns=names)

    since = row["mark"]
    if src["accept_changes"] or file is None or file.id != row["file_id"] or row["whole_at"] is None \
            or T.now() - T.aware(row["whole_at"]) > WHOLE_EVERY:
        since = None
    if since is not None:
        got = read_changes(c, secret, settings, reading, since)
        if got.names == row["columns"]:
            done = C.clean(got.names, _dicts(got.names, got.rows), reading.steps, kinds, reading.key)
            last = list(csv.reader(io.StringIO(store.read(file.storage_key, settings.max_file_bytes).decode(), newline="")))
            if last and last[0] == done.columns:
                merged = {r[reading.key]: r for r in _dicts(done.columns, last[1:])}
                changed = {r[got.names.index(reading.key)] for r in got.rows}
                deleted = len(merged.keys() - got.keys)
                merged = {k: r for k, r in merged.items() if k in got.keys and k not in changed}
                if len(got.keys - merged.keys() - changed) <= row["left_out"]:
                    merged |= {r[reading.key]: r for r in done.rows}
                    said = [f"Read {len(got.rows):,} {'row' if len(got.rows) == 1 else 'rows'} that may have changed, of {len(got.keys):,}"]
                    if deleted:
                        said.append(f"{deleted:,} {'row is' if deleted == 1 else 'rows are'} no longer in the source")
                    return Got(_whole_file(settings, done.columns, list(merged.values())), "csv",
                               ". ".join([*said, *filter(None, [done.said()])]), row["version"], got.mark or since, got.names,
                               len(got.keys - merged.keys()), whole=False)
    got = read_changes(c, secret, settings, reading, None)
    done = C.clean(got.names, _dicts(got.names, got.rows), reading.steps, kinds, reading.key)
    return Got(_whole_file(settings, done.columns, done.rows), "csv", done.said(), row["version"], got.mark, got.names,
               len(got.rows) - len(done.rows))


def remember(conn: Connection, settings: Settings, src, got: Got, file_id: str) -> None:
    """Where this pull stopped. Without a file of its own, the one before it holds the same rows."""
    if not got.version:
        return
    x = T.source_readings
    if not file_id:
        before = S.in_use(conn, src, f"{src['name']}.csv")
        file_id = before.id if before else ""
    values: dict[str, Any] = {"mark": got.mark, "columns": got.columns, "left_out": got.left_out, "file_id": file_id or None}
    if got.whole:
        values["whole_at"] = T.now()
    conn.execute(x.update().where(x.c.source_id == src["id"], x.c.version == got.version).values(**values))


# --------------------------------------------------------------------------- definitions
def try_out(c: S.Postgres | S.WebFile, secret: str, settings: Settings, reading: Reading) -> dict:
    """What the steps do to the rows there are now (the first thousand of a database table), before anything is saved."""
    marks: list[str] = []
    types: dict[str, int] = {}
    if isinstance(c, S.Postgres):
        with S._reading(c, secret) as conn:
            names, types = S.columns_of(conn, c)
            marks = [n for n, t in types.items() if t in _MARKS]
            if reading.key:
                _check_columns(c, reading, names, types)
            rows = _dicts(names, S.rows_of(conn, c, names, SAMPLE, settings.max_file_bytes, sample=SAMPLE))
    elif reading.key:
        raise S.SourceError("Only a database can be asked for changes. A web file is always read whole")
    else:
        names, rows = _table(c, secret, settings, S.read)
    kinds = C.kinds_of(names, rows)
    for n in names:
        if known := _KINDS.get(types.get(n, 0)):
            kinds[n] = C.Kind.model_validate({"kind": known})
    try:
        done = C.clean(names, rows, reading.steps, kinds, reading.key)
    except CleaningError as exc:
        raise S.SourceError(str(exc)) from exc
    unique = [n for n in names if rows and all(not P.is_null(r[n]) for r in rows) and len({r[n] for r in rows}) == len(rows)]
    if reading.key and rows and reading.key not in unique:
        raise S.SourceError(f"{reading.key} is empty or the same in several rows, so it cannot tell rows apart")
    return {"columns": [{"name": n, "kind": kinds[n].kind} for n in names], "changed_by": marks, "keys": unique if types else [],
            "sample": bool(types) and len(rows) == SAMPLE, "before": len(rows), "after": len(done.rows), "steps": done.notes,
            "result": {"columns": done.columns, "rows": [[r.get(n, "")[:200] for n in done.columns] for r in done.rows[:5]]},
            "kinds": {n: k.model_dump() for n, k in kinds.items()}}


def config_of(conn: Connection, settings: Settings, ws: str, source_id: str) -> tuple[S.Postgres | S.WebFile, str]:
    s = T.data_sources
    row = conn.execute(sa.select(s).where(s.c.workspace_id == ws, s.c.id == source_id)).mappings().one()
    return S._load(row, settings)


def save(conn: Connection, ws: str, source_id: str, reading: Reading, kinds: dict) -> None:
    """Used from the next pull on, which reads everything."""
    x = T.source_readings
    conn.execute(x.delete().where(x.c.source_id == source_id))
    if reading.steps or reading.key:
        conn.execute(x.insert().values(source_id=source_id, workspace_id=ws, version=T.new_id("rdg"), reading=reading.model_dump(mode="json"),
                                       kinds=kinds, mark=None, columns=[], left_out=0, file_id=None, whole_at=None))


def read_whole(conn: Connection, source_id: str) -> None:
    """Read everything at the next pull."""
    conn.execute(T.source_readings.update().where(T.source_readings.c.source_id == source_id)
                 .values(mark=None, version=T.new_id("rdg")))
