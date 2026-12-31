"""Reading a table of a MySQL or MariaDB database, for a scheduled pull. The same as PostgreSQL in ``sources``, in its own words.

* **Read only, and one moment.** All queries of a pull run in one READ ONLY transaction, REPEATABLE READ. A table that keeps no moments,
  such as one of MyISAM, is read as it is meanwhile.
* **TLS with a verified certificate or nothing.** The password is sent only after that.
* **As text.** Times are in UTC, bytes in hexadecimal digits, and MySQL's day 0000-00-00 is an empty cell, because it is no day.
"""
from __future__ import annotations

import os
import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import certifi
import pymysql
from pymysql.cursors import SSCursor

from . import sources as S
from .webhooks import resolve

_BYTES = {"binary", "varbinary", "tinyblob", "blob", "mediumblob", "longblob"}
_SHAPES = {"geometry", "point", "linestring", "polygon", "multipoint", "multilinestring", "multipolygon", "geometrycollection", "geomcollection"}
_WHOLE = ("tinyint", "smallint", "mediumint", "int", "bigint")
KINDS = {**dict.fromkeys((*_WHOLE, "decimal", "float", "double", "year"), "number"), **dict.fromkeys(("date", "datetime", "timestamp"), "date")}
# As in ``source_reading``: the type of a column that can say when a row changed -> the type a mark is read as, what is read twice, and
# the latest moment believed.
MARKS: dict[str, tuple[str, str, str | None]] = {
    "timestamp": ("DATETIME(6)", "INTERVAL 1 HOUR", "UTC_TIMESTAMP(6)"),
    "datetime": ("DATETIME(6)", "INTERVAL 1 HOUR", "UTC_TIMESTAMP(6) - INTERVAL 12 HOUR"),
    "date": ("DATE", "INTERVAL 1 DAY", "UTC_DATE() - INTERVAL 1 DAY"),
    **dict.fromkeys((*_WHOLE, "decimal"), ("DECIMAL(65, 20)", "1000", None))}


def _name(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _said(exc: Exception) -> str:
    """What the server said, without its number."""
    return S._first_line(Exception(exc.args[1] if len(exc.args) > 1 else exc))


def _context(c: S.MySQL) -> ssl.SSLContext:
    ctx = ssl.create_default_context(cadata=c.ca_certificate) if c.ca_certificate else ssl.create_default_context(cafile=certifi.where())
    ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT  # the certificates that MySQL makes for itself lack a part that newer Pythons ask for
    return ctx


@contextmanager
def _reading(c: S.MySQL, password: str) -> Iterator[Any]:
    try:
        ctx = _context(c)
    except (ssl.SSLError, ValueError) as exc:
        raise S.SourceError("The CA certificate cannot be read. Paste all of it, from BEGIN CERTIFICATE to END CERTIFICATE") from exc
    try:
        wire = socket.create_connection((resolve(c.host), c.port), 10)
    except OSError as exc:
        raise S.SourceError(f"Could not connect ({type(exc).__name__})") from exc
    held = socket.socket(fileno=os.dup(wire.fileno()))  # TLS takes the first one over
    # Given a context, PyMySQL refuses a server that offers no TLS before it says who it is. Versions before 1.2 went on without.
    conn = pymysql.connect(host=c.host, port=c.port, user=c.user, password=password.encode(), database=c.database, ssl=ctx, charset="utf8mb4",
                           cursorclass=SSCursor, program_name="DataGram", defer_connect=True)
    ready = False
    try:
        with S._deadline(lambda: held.shutdown(socket.SHUT_RDWR)):
            conn.connect(wire)
            ready = True
            for setting in ("time_zone = '+00:00'", "sql_mode = ''"):
                ask(conn, f"SET SESSION {setting}")
            for limit in (f"max_execution_time = {S.MAX_SECONDS * 1000}", f"max_statement_time = {S.MAX_SECONDS}"):
                try:
                    ask(conn, f"SET SESSION {limit}")
                except pymysql.err.MySQLError as exc:
                    if exc.args[0] != 1193:  # MySQL knows the first of them and MariaDB the second
                        raise
            ask(conn, "SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            ask(conn, "START TRANSACTION READ ONLY")
            yield conn
    except pymysql.err.MySQLError as exc:
        original = getattr(exc, "original_exception", None)
        if isinstance(original, ssl.SSLCertVerificationError):
            raise S.SourceError(f"The server's certificate is not valid: {original.verify_message}") from exc
        raise S.SourceError(f"{'The database refused' if ready else 'Could not connect'}: {_said(exc)}") from exc
    finally:
        conn._force_close()  # without a goodbye, which would first read what is left of a long answer
        held.close()
        wire.close()


def ask(conn: Any, query: str) -> list[tuple]:
    with conn.cursor() as cur:
        cur.execute(query)  # without values apart, as in ``sources``
        return list(cur.fetchall())


def tables(c: S.MySQL, password: str) -> list[dict]:
    """Tables and views of the database that this login may read something of."""
    with _reading(c, password) as conn:
        rows = ask(conn, "SELECT DISTINCT table_name FROM information_schema.columns WHERE table_schema = DATABASE() AND privileges LIKE '%select%' "
                         "ORDER BY 1 LIMIT 500")
    return [{"schema": c.database, "table": t} for t, in rows]


def columns_of(conn: Any, c: S.MySQL) -> tuple[list[str], dict[str, str]]:
    """The columns to read, and the type of every column of the table."""
    if not c.table:
        raise S.SourceError("Choose a table or view")
    types = {str(n): str(t).lower() for n, t in ask(conn, "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = DATABASE() "
                                                    f"AND table_name = {conn.escape(c.table)} AND privileges LIKE '%select%' ORDER BY ordinal_position")}
    if not types:
        raise S.SourceError(f"There is no table or view {c.table}, or this login may not read it")
    return S.chosen(c, types), types


def _text(name: str, kind: str) -> str:
    n = _name(name)
    if kind in _BYTES:
        n = f"HEX({n})"
    elif kind in _SHAPES:
        n = f"ST_AsText({n})"
    elif kind == "bit":
        n = f"{n} + 0"
    text = f"CAST({n} AS CHAR)"
    return f"IF({text} LIKE '0000-00-00%', NULL, {text})" if kind in ("date", "datetime", "timestamp") else text


def rows_of(conn: Any, c: S.MySQL, names: list[str], types: dict[str, str], max_rows: int, max_bytes: int, sample: int = 0, where: str = "") -> list[list[str]]:
    fields = ", ".join(f"LEFT({_text(n, types[n])}, {S.MAX_CELL + 1})" for n in names)
    with conn.cursor() as cur:
        cur.execute(f"SELECT {fields} FROM {_name(c.table)} {where} LIMIT {sample or max_rows + 1}")
        return S.taken(cur.fetchall_unbuffered(), c, names, max_rows, max_bytes)


def read(c: S.MySQL, password: str, max_rows: int, max_bytes: int, sample: int = 0) -> tuple[list[str], list[list[str]]]:
    with _reading(c, password) as conn:
        names, types = columns_of(conn, c)
        return names, rows_of(conn, c, names, types, max_rows, max_bytes, sample)


def newest(conn: Any, c: S.MySQL, by: str, kind: str) -> str | None:
    """The mark of a pull: the highest value of the column, but none from the future. MySQL cannot count back from a day like
    0000-00-00, so that is no mark, and the next pull reads every row."""
    read_as, twice, latest = MARKS[kind]
    top = f"MAX({_name(by)})"
    if latest:
        top = f"CASE WHEN {top} IS NULL OR {top} > {latest} THEN {latest} WHEN CAST({top} AS {read_as}) - {twice} IS NOT NULL THEN {top} END"
    return ask(conn, f"SELECT CAST({top} AS CHAR) FROM {_name(c.table)}")[0][0]


def changed_since(conn: Any, by: str, kind: str, since: str) -> str:
    """The condition for the rows to read again."""
    read_as, twice, _ = MARKS[kind]
    return f"WHERE {_name(by)} >= CAST({conn.escape(since)} AS {read_as}) - {twice} OR {_name(by)} IS NULL"
