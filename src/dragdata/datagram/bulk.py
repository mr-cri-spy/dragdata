"""Write many rows at once. PostgreSQL takes them as one stream (COPY), which is several times faster than INSERT.

What is stored is the same either way. A row that breaks a rule of the table fails the whole transaction, as before.
"""
from __future__ import annotations

import functools
import hashlib
import json
import logging
from collections.abc import Callable, Iterator, Sequence
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from . import waking

log = logging.getLogger("datagram.bulk")
CHUNK = 1000
_dumps = json.JSONEncoder().encode  # the encoder is made once, not for every value


def _defaults(table: sa.Table, given: dict) -> dict[str, Callable[[], Any]]:
    """The columns a row does not give, which SQLAlchemy would fill in from the table's definition."""
    out: dict[str, Callable[[], Any]] = {}
    for c in table.columns:
        if c.name not in given and c.default is not None:
            arg = getattr(c.default, "arg", None)
            out[c.name] = functools.partial(arg, None) if callable(arg) else functools.partial(lambda v: v, arg)
    return out


def _stream(conn: Connection, target: str, columns: list[sa.Column], rows: Sequence[dict], extra: dict[str, Callable[[], Any]]) -> None:
    driver: Any = conn.connection.driver_connection
    names = ", ".join(f'"{c.name}"' for c in columns)
    plan = [(c.name, isinstance(c.type, sa.JSON), extra.get(c.name)) for c in columns]

    last: Any = conn  # the values of one row of a file share one place, so it is written out once
    text = ""

    def cells(row: dict) -> Iterator[Any]:
        nonlocal last, text
        for name, is_json, made in plan:
            v = made() if made else row[name]
            if is_json:  # an empty value is stored as JSON null, as SQLAlchemy does
                if type(v) is not dict:
                    v = _dumps(v)
                elif v is last:
                    v = text
                else:
                    last, text = v, _dumps(v)
                    v = text
            yield v
    if target.strip('"') in waking.WATCHED:
        waking.touched(conn)  # this way passes by SQLAlchemy, which would have told it
    with driver.cursor() as cur, cur.copy(f"COPY {target} ({names}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row(tuple(cells(row)))


def insert(conn: Connection, table: sa.Table, rows: Sequence[dict]) -> None:
    """Every row must give the same columns."""
    if not rows:
        return
    if conn.dialect.name != "postgresql":
        for i in range(0, len(rows), CHUNK):
            conn.execute(table.insert(), list(rows[i:i + CHUNK]))
        return
    extra = _defaults(table, rows[0])
    _stream(conn, f'"{table.name}"', [c for c in table.columns if c.name in rows[0] or c.name in extra], rows, extra)


def update(conn: Connection, table: sa.Table, rows: Sequence[dict]) -> None:
    """Set the given columns of the rows with these ids."""
    if not rows:
        return
    names = [n for n in rows[0] if n != "id"]
    if conn.dialect.name != "postgresql" or len(rows) < 50:
        statement = table.update().where(table.c.id == sa.bindparam("_id")).values({n: sa.bindparam(f"_{n}") for n in names})
        for i in range(0, len(rows), CHUNK):
            conn.execute(statement, [{f"_{n}": v for n, v in r.items()} for r in rows[i:i + CHUNK]])
        return
    columns = sorted(rows[0])
    listed = ", ".join(f'"{n}"' for n in columns)
    waiting = f'"new_{hashlib.sha256((table.name + listed).encode()).hexdigest()[:16]}"'
    conn.exec_driver_sql(f'CREATE TEMP TABLE IF NOT EXISTS {waiting} ON COMMIT DROP AS SELECT {listed} FROM "{table.name}" LIMIT 0')
    conn.exec_driver_sql(f"TRUNCATE {waiting}")
    _stream(conn, waiting, [table.c[n] for n in columns], rows, {})
    sets = ", ".join(f'"{n}" = n."{n}"' for n in names)
    conn.exec_driver_sql(f'UPDATE "{table.name}" t SET {sets} FROM {waiting} n WHERE t.id = n.id')


ENOUGH = 5_000  # from this many new rows on, the database is told at once


def counted(engine: Engine, tables: Sequence[sa.Table]) -> None:
    """Let PostgreSQL look at these tables again after a large load.

    It does so by itself, but only a minute or two later. Until then it takes them for as small as before, and can choose
    a way through them that takes minutes for a page. A table that somebody else is looking at is left to them.
    The rows are safe by then, so a failure here is no failure of the load.
    """
    if engine.dialect.name != "postgresql":
        return
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            for t in tables:  # one at a time, so that no lock is kept for the next
                conn.exec_driver_sql(f'ANALYZE (SKIP_LOCKED) "{t.name}"')
    except SQLAlchemyError as exc:
        log.warning("Tables were not analysed after a large load: %s", type(exc).__name__)
