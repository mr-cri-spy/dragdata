"""Scheduled pulls: read a table from an outside system on a schedule, through the ordinary file path.

* **A pull is a file.** The rows are saved as ``<name>.csv`` and loaded like an upload, so every value still
  leads to a file, a row and a column, and a newer pull replaces the one before it.
* **Read only.** PostgreSQL, and MySQL or MariaDB (``mysql``), are read in a READ ONLY transaction, from one table or view the owner
  named. There is no place to type SQL.
* **A bad pull does not replace good data.** An empty result, a missing column, or less than half the rows of
  the last pull is held until an owner says to load it.
* **Checked before it replaces anything,** where an owner said what must be true: see ``source_checks``.
* **Cleaned on the way in, and only what changed is read,** if an owner says so: see ``source_reading``.
* **Or the other system sends its rows**, and the pull reads the table they change: see ``intake``.
* **Or the newest file of a bucket is read**, where another system leaves one every night: see ``buckets``.
* **Or a file that comes by email**, from a sender that the owner names: see ``mailbox``.
* **Or a file on an SFTP server**, as banks and carriers offer: see ``sftp_files``.
* **Or a web API is asked for its rows**, page by page: see ``web_pages``.
* **Or Tally is asked**, when it is open on the same computer: see ``tally``.
* **Or a folder of this computer is read**, the one that was chosen at the computer itself: see ``drop_folder``.
* **Public internet only**, except for these two, with verified TLS, or for SFTP with the server key that an owner confirmed. Addresses are checked and pinned as for webhooks, and again at
  every redirect. Passwords and tokens are stored encrypted and never returned.
"""
from __future__ import annotations

import csv
import hashlib
import http.client
import io
import json
import logging
import os
import re
import socket
import ssl
import tempfile
import threading
import urllib.parse
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Literal

import certifi
import psycopg
import pymysql
import sqlalchemy as sa
from cryptography.fernet import InvalidToken
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator
from sqlalchemy.engine import Connection, Engine

from . import attached
from . import cashflow_feed as F
from . import db as T
from .carry import PULLED
from .config import Settings
from .extract import ExtractionError, extract
from .pipeline import ACTIVE_STATES, jsonable
from .storage import ObjectStore, StorageError
from .webhooks import WebhookError, _PinnedConnection, check_url, resolve

if TYPE_CHECKING:
    from .combine import Made, Tables

log = logging.getLogger("datagram.sources")
ARRIVAL = "arrival"  # soon after rows were sent, or a file came
EVERY = {"hour": timedelta(hours=1), "day": timedelta(days=1), "week": timedelta(days=7)}
LEASE = timedelta(minutes=10)
SOON = timedelta(seconds=10)
A_WHILE = timedelta(minutes=5)
MAX_SECONDS = 180  # for one pull, whatever the other side does
MAX_CELL = 20_000
MAX_PER_WORKSPACE = 20
STOP_AFTER_FAILURES = 5
KEEP_RUNS = 50
_SHEET = re.compile(r"^/spreadsheets/d/([A-Za-z0-9_-]{20,})(?:/|$)")
_TYPES = {"text/csv": "csv", "application/json": "json",
          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx"}


class SourceError(ValueError):
    pass


class NotNow(SourceError):
    """It will pass by itself, so it is tried again before the next pull is due."""


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Postgres(_Config):
    kind: Literal["postgres"]
    host: str = Field(min_length=3, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(default=5432, ge=1024, le=65535)
    database: str = Field(min_length=1, max_length=63)
    user: str = Field(min_length=1, max_length=200)
    db_schema: str = Field(default="public", alias="schema", min_length=1, max_length=63)
    table: str = Field(default="", max_length=63)
    columns: list[Annotated[str, Field(max_length=63)]] = Field(default_factory=list, max_length=500)  # empty: all
    ca_certificate: str = Field(default="", max_length=20_000)  # for servers that sign their own certificate


class MySQL(_Config):
    """MariaDB too. What PostgreSQL calls a schema is a database here."""
    kind: Literal["mysql"]
    host: str = Field(min_length=3, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(default=3306, ge=1024, le=65535)
    database: str = Field(min_length=1, max_length=64)
    user: str = Field(min_length=1, max_length=80)
    table: str = Field(default="", max_length=64)
    columns: list[Annotated[str, Field(max_length=64)]] = Field(default_factory=list, max_length=500)  # empty: all
    ca_certificate: str = Field(default="", max_length=20_000)


class WebFile(_Config):
    kind: Literal["web"]
    url: str = Field(min_length=9, max_length=2000)

    @model_validator(mode="after")
    def _address(self) -> WebFile:
        self.url = csv_link(self.url)
        return self


_NAME = r"^[^\x00-\x20\x7f-\uffff]*$"


class WebApi(_Config):
    """An address that answers with rows as JSON. ``rows`` and ``next`` are places in the answer, such as ``data.items``."""
    kind: Literal["api"]
    url: str = Field(min_length=9, max_length=2000)
    rows: str = Field(default="", max_length=200)  # empty: the only list there is
    secret_in: Literal["bearer", "basic", "header", "address"] = "bearer"
    secret_name: str = Field(default="", max_length=80, pattern=_NAME)  # of the header, or of the part of the address
    # link: a Link header. next: the answer holds the address. cursor: it holds a mark that goes into param. last: a value of the
    # last row goes into param. page and offset: param counts pages or rows.
    pages: Literal["one", "link", "next", "cursor", "last", "page", "offset"] = "one"
    next: str = Field(default="", max_length=200)
    param: str = Field(default="", max_length=80, pattern=_NAME)

    @model_validator(mode="after")
    def _complete(self) -> WebApi:
        self.url = self.url.strip()
        if check_url(self.url).fragment:
            raise ValueError("Leave out what comes after # in the address")
        if self.secret_in in ("header", "address") and not self.secret_name:
            raise ValueError("Say what the key is called")
        if self.secret_in == "header" and (not re.fullmatch(r"[A-Za-z0-9_-]+", self.secret_name) or self.secret_name.lower() in _OURS):
            raise ValueError(f"A key cannot be sent as {self.secret_name}")
        if self.pages in ("next", "cursor", "last") and not self.next:
            raise ValueError("Say where the answer tells the next page")
        if self.pages in ("cursor", "last", "page", "offset") and not self.param:
            raise ValueError("Say what the part of the address is called that asks for the next page")
        return self


_OURS = {"host", "connection", "content-length", "transfer-encoding", "accept", "accept-encoding", "user-agent", "upgrade", "te", "expect"}


class Bucket(_Config):
    """A file in a store that speaks the protocol of Amazon S3. With a * in its path, the newest one that fits, or every one."""
    kind: Literal["bucket"]
    url: str = Field(min_length=9, max_length=300)  # of the store, without the bucket
    region: str = Field(default="", max_length=40, pattern=r"^[a-z0-9-]*$")  # empty: as the address says
    bucket: str = Field(min_length=3, max_length=63, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
    path: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00-\x1f]+$")
    user: str = Field(min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")  # the access key ID, which is no secret
    every_file: bool = False  # for a system that leaves only the new rows each time
    key: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=3)  # a later row replaces an earlier one
    _file: str = PrivateAttr(default="")  # which one was read, or the last of them
    _files: int = PrivateAttr(default=1)

    @model_validator(mode="after")
    def _address(self) -> Bucket:
        u = check_url(self.url.strip().rstrip("/"))
        if u.path or u.query or u.fragment:
            raise ValueError("Give only the address of the store, such as https://s3.ap-south-1.amazonaws.com. The bucket has its own field")
        self.url = f"https://{u.hostname}"
        self.path = self.path.lstrip("/")
        if not self.path or self.path.endswith("/"):
            raise ValueError("Say which file of the folder, such as exports/orders-*.csv")
        if self.every_file and "*" not in self.path:
            raise ValueError("To read every file, put a * in the path where their names differ")
        if self.key and not self.every_file:
            raise ValueError("Columns that tell rows apart are only needed when every file is read")
        return self


class Mail(_Config):
    """A file that one sender attaches to mails. The newest one, or every one."""
    kind: Literal["mail"]
    host: str = Field(min_length=3, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    user: str = Field(min_length=1, max_length=200, pattern=r"^[\x21-\x7e]+$")
    folder: str = Field(default="INBOX", min_length=1, max_length=200, pattern=r"^[\x20-\x7e]+$")
    sender: str = Field(min_length=4, max_length=254, pattern=r"^[A-Za-z0-9._%+'=/-]*@[A-Za-z0-9.-]+$")  # without a name: anybody of that domain
    subject: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f]*$")  # has to be in it
    path: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f/\\]+$")  # the name of the file
    every_file: bool = False  # also without a *, as many senders use the same name each day
    key: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=3)
    _file: str = PrivateAttr(default="")
    _files: int = PrivateAttr(default=1)

    @model_validator(mode="after")
    def _complete(self) -> Mail:
        if self.key and not self.every_file:
            raise ValueError("Columns that tell rows apart are only needed when every file is read")
        return self


class Sftp(_Config):
    """A file on an SFTP server. With a * in its path, the newest one that fits, or every one."""
    kind: Literal["sftp"]
    host: str = Field(min_length=3, max_length=253, pattern=r"^[A-Za-z0-9.-]+$")
    port: int = Field(default=22, ge=22, le=65535)
    # Nobody else vouches for an SFTP server, as others do for a web address. So an owner says which key is the right one. Empty: to see it
    host_key: str = Field(default="", max_length=400)
    user: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")
    path: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00-\x1f]+$")  # from where the login starts, or from the top with a /
    every_file: bool = False
    key: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=3)
    _file: str = PrivateAttr(default="")
    _files: int = PrivateAttr(default=1)

    @model_validator(mode="after")
    def _complete(self) -> Sftp:
        if 22 < self.port < 1024:
            raise ValueError("The port has to be 22, or 1024 and more")
        if self.host_key.strip():
            m = _PRINT.search(self.host_key)  # also out of the line that ssh-keygen prints
            if m is None:
                raise ValueError("The fingerprint of the server looks like SHA256: and 43 letters, digits, + or / after it")
            self.host_key = m[0]
        else:
            self.host_key = ""
        self.path = self.path.strip()
        if any(p in ("", ".", "..") for p in self.path.removeprefix("/").split("/")):
            raise ValueError("Say which file of the folder, such as out/orders-*.csv")
        if self.every_file and "*" not in self.path:
            raise ValueError("To read every file, put a * in the path where their names differ")
        if self.key and not self.every_file:
            raise ValueError("Columns that tell rows apart are only needed when every file is read")
        return self


_PRINT = re.compile(r"SHA256:[A-Za-z0-9+/]{43}(?![A-Za-z0-9+/])")


class Folder(_Config):
    """Files in the one folder that was chosen at the computer itself (drop_folder.py). Without a path, only to see what is there."""
    kind: Literal["folder"]
    path: str = Field(default="", max_length=500, pattern=r"^[^\x00-\x1f]*$")
    every_file: bool = False
    key: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(default_factory=list, max_length=3)
    _file: str = PrivateAttr(default="")
    _files: int = PrivateAttr(default=1)

    @model_validator(mode="after")
    def _within(self) -> Folder:
        self.path = self.path.strip().replace("\\", "/")
        if self.path and (":" in self.path or any(p in ("", ".", "..") for p in self.path.split("/"))):
            raise ValueError("Say the file as it is called inside the folder, such as orders-*.csv or exports/orders-*.csv")
        if self.every_file and "*" not in self.path:
            raise ValueError("To read every file, put a * where their names differ")
        if self.key and not self.every_file:
            raise ValueError("Columns that tell rows apart are only needed when every file is read")
        return self


class Tally(_Config):
    """TallyPrime on this same computer, so there is no host to say. Which day is the first stays the same, so that rows do not fall out."""
    kind: Literal["tally"]
    port: int = Field(default=9000, ge=1024, le=65535)
    company: str = Field(default="", max_length=200, pattern=r"^[^\x00-\x1f]*$")
    what: Literal["sales", "orders", "receipts", "ledgers"] = "sales"
    since: date
    _left: int = PrivateAttr(default=0)  # vouchers of this kind without an amount or a number that could be read


class Pushed(_Config):
    """Rows that the other system sends (intake.py). There is nothing to fetch, only a table of our own to read."""
    kind: Literal["push"]
    key: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=3)
    _table: tuple[list[str], list[list[str]]] | None = PrivateAttr(default=None)

    @property
    def table(self) -> tuple[list[str], list[list[str]]]:
        if self._table is None:
            raise SourceError("Nothing has been sent yet")
        return self._table

    @table.setter
    def table(self, v: tuple[list[str], list[list[str]]]) -> None:
        self._table = v


Database = Postgres | MySQL
Config = Annotated[Postgres | MySQL | WebFile | WebApi | Bucket | Mail | Sftp | Folder | Tally, Field(discriminator="kind")]
Outside = Postgres | MySQL | WebFile | WebApi | Bucket | Mail | Sftp | Folder | Tally | Pushed


def csv_link(url: str) -> str:
    """The address itself, or for a Google Sheet the address that downloads the open tab as CSV."""
    u = check_url(url.strip())
    m = _SHEET.match(u.path) if (u.hostname or "").lower() == "docs.google.com" else None
    if m is None:
        return url.strip()
    gid = (urllib.parse.parse_qs(u.fragment).get("gid") or urllib.parse.parse_qs(u.query).get("gid") or [""])[0]
    return f"https://docs.google.com/spreadsheets/d/{m[1]}/export?format=csv" + (f"&gid={gid}" if gid.isdigit() else "")


def host_of(c: Outside) -> str:
    if isinstance(c, Pushed):
        return ""
    if isinstance(c, Tally | Folder):
        return "localhost"
    return c.host if isinstance(c, Database | Mail | Sftp) else urllib.parse.urlsplit(c.url).hostname or ""


# --------------------------------------------------------------------------- reading
@contextmanager
def _deadline(stop: Callable[[], None], seconds: float | None = None) -> Iterator[None]:
    """Cut the connection if the other side stops answering or trickles data for ever."""
    fired = threading.Event()

    def fire() -> None:
        fired.set()
        stop()
    timer = threading.Timer(MAX_SECONDS if seconds is None else seconds, fire)
    timer.daemon = True
    timer.start()
    try:
        yield
        if fired.is_set():  # a cut connection can look like the end of the data
            raise ValueError("cut")
    except (psycopg.Error, pymysql.err.MySQLError, OSError, http.client.HTTPException, ValueError) as exc:
        if fired.is_set():
            raise SourceError(f"The other system took longer than {MAX_SECONDS // 60} minutes") from exc
        raise
    finally:
        timer.cancel()


def _connect(c: Postgres, password: str) -> psycopg.Connection:
    address = resolve(c.host)
    ca = certifi.where()
    made = None
    try:
        if c.ca_certificate:
            fd, made = tempfile.mkstemp(suffix=".pem")
            with os.fdopen(fd, "w") as f:
                f.write(c.ca_certificate)
            ca = made
        return psycopg.connect(host=c.host, hostaddr=address, port=c.port, dbname=c.database, user=c.user,
                               password=password, sslmode="verify-full", sslrootcert=ca, connect_timeout=10,
                               application_name="DataGram", prepare_threshold=None)
    finally:
        if made:
            os.unlink(made)


@contextmanager
def _reading(c: Postgres, password: str) -> Iterator[psycopg.Connection]:
    try:
        conn = _connect(c, password)
    except psycopg.Error as exc:
        raise SourceError(f"Could not connect: {_first_line(exc)}") from exc

    def cut() -> None:
        with socket.socket(fileno=os.dup(conn.fileno())) as s:
            s.shutdown(socket.SHUT_RDWR)
    try:
        with _deadline(cut):
            conn.read_only, conn.isolation_level = True, psycopg.IsolationLevel.REPEATABLE_READ  # one moment for all queries
            for setting, value in (("statement_timeout", f"{MAX_SECONDS}s"), ("timezone", "UTC"), ("datestyle", "ISO")):
                conn.execute("SELECT set_config(%s, %s, true)", (setting, value))
            yield conn
    except psycopg.Error as exc:
        raise SourceError(f"The database refused: {_first_line(exc)}") from exc
    finally:
        conn.close()


def _first_line(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    return text[0][:300] if text else type(exc).__name__


def tables(c: Postgres, password: str) -> list[dict]:
    """Tables and views this login can read, without the system's own."""
    with _reading(c, password) as conn:
        rows = conn.execute("""SELECT n.nspname, r.relname FROM pg_class r JOIN pg_namespace n ON n.oid = r.relnamespace
            WHERE r.relkind IN ('r', 'v', 'm', 'p', 'f') AND n.nspname NOT LIKE 'pg\\_%' AND n.nspname <> 'information_schema'
            AND has_schema_privilege(n.oid, 'USAGE') AND has_table_privilege(r.oid, 'SELECT')
            ORDER BY 1, 2 LIMIT 500""").fetchall()
    return [{"schema": s, "table": t} for s, t in rows]


def columns_of(conn: psycopg.Connection, c: Postgres) -> tuple[list[str], dict[str, int]]:
    """The columns to read, and the type of every column of the table."""
    if not c.table:
        raise SourceError("Choose a table or view")
    source = sql.Identifier(c.db_schema, c.table)
    types = {d.name: d.type_code for d in conn.execute(sql.SQL("SELECT * FROM {} LIMIT 0").format(source)).description or []}
    return chosen(c, types), types


def chosen(c: Database, types: Collection[str]) -> list[str]:
    if missing := [n for n in c.columns if n not in types]:
        raise SourceError(f"{c.table} has no column {missing[0]!r}")
    names = [n for n in types if n in c.columns] if c.columns else list(types)
    if not names:
        raise SourceError(f"{c.table} has no columns")
    return names


def rows_of(conn: psycopg.Connection, c: Postgres, names: list[str], max_rows: int, max_bytes: int, sample: int = 0,
            where: sql.Composable = sql.SQL("")) -> list[list[str]]:
    # As text, cut just past the limit: a huge value is noticed without being fetched whole.
    fields = sql.SQL(", ").join(sql.SQL("left({}::text, {})").format(sql.Identifier(n), MAX_CELL + 1) for n in names)
    query = sql.SQL("SELECT {} FROM {} {} LIMIT {}").format(fields, sql.Identifier(c.db_schema, c.table), where, sample or max_rows + 1)
    with conn.cursor(name="datagram_pull") as cur:
        cur.itersize = 500
        cur.execute(query)  # without values apart: a column may be called "GST %", which would then be taken for one
        return taken(cur, c, names, max_rows, max_bytes)


def taken(found: Iterable[Sequence[str | None]], c: Database, names: list[str], max_rows: int, max_bytes: int) -> list[list[str]]:
    """The rows as they come, until there are too many."""
    rows: list[list[str]] = []
    size = 0
    for row in found:
        cells = ["" if v is None else v for v in row]
        for n, v in zip(names, cells):
            if len(v) > MAX_CELL:
                raise SourceError(f"{n} holds a value longer than {MAX_CELL:,} characters. Leave that column out")
            size += len(v.encode()) + 1
        if len(rows) >= max_rows:
            raise SourceError(f"{c.table} has more than {max_rows:,} rows. Pull a view that returns fewer")
        if size > max_bytes:
            raise SourceError(f"{c.table} is larger than {max_bytes // (1024 * 1024)} MB. Pull a view that returns less")
        rows.append(cells)
    return rows


def read_postgres(c: Postgres, password: str, max_rows: int, max_bytes: int, sample: int = 0) -> tuple[list[str], list[list[str]]]:
    with _reading(c, password) as conn:
        names, _ = columns_of(conn, c)
        return names, rows_of(conn, c, names, max_rows, max_bytes, sample)


def read_database(c: Database, password: str, max_rows: int, max_bytes: int, sample: int = 0) -> tuple[list[str], list[list[str]]]:
    if isinstance(c, MySQL):
        from . import mysql  # it builds on this module
        return mysql.read(c, password, max_rows, max_bytes, sample)
    return read_postgres(c, password, max_rows, max_bytes, sample)


def as_csv(names: list[str], rows: list[list[str]]) -> bytes:
    """Sorted, because a database returns rows in any order and the same rows must give the same file."""
    return as_written(names, sorted(rows)).encode()


def in_place(body: bytes, last: bytes) -> bytes:
    """The same rows, those of the last file where they were in it. Otherwise one new row near the top would move all that follow.
    A place that became free goes to a new row, or else to the last one."""
    names, *rows = csv.reader(io.StringIO(body.decode(), newline=""))
    had, *before = csv.reader(io.StringIO(last.decode(), newline=""))
    if had != names:
        return body
    waiting = Counter(map(tuple, rows))
    out: list[list[str] | None] = []
    for r in before:
        k = tuple(r)
        out.append(r if waiting[k] > 0 else None)
        waiting[k] -= 1
    free = [i for i, r in enumerate(out) if r is None]
    new = [list(k) for k in sorted(waiting.elements())]
    for i, r in zip(free, new):
        out[i] = r
    for i in free[len(new):]:
        while out and out[-1] is None:
            out.pop()
        if i < len(out):
            out[i] = out.pop()
    return as_written(names, [r for r in out if r is not None] + new[len(free):]).encode()


def as_written(names: list[str], rows: list[list[str]]) -> str:
    """A table as a file that DataGram reads back as it was. The names are all in quotes, which says that a comma is between the
    values, where something in the file could be taken for that instead. The values too if there is one column, as one name alone
    could be a title. Not always, so that the same rows still give the file they gave before."""
    unsure = any(ch in text for row in (names, *rows) for text in row for ch in ";\t|")
    out = io.StringIO()
    csv.writer(out, lineterminator="\n", quoting=csv.QUOTE_ALL if unsure else csv.QUOTE_MINIMAL).writerow(names)
    csv.writer(out, lineterminator="\n", quoting=csv.QUOTE_ALL if unsure and len(names) == 1 else csv.QUOTE_MINIMAL).writerows(rows)
    return out.getvalue()


Opener = Callable[[str], http.client.HTTPConnection]


def get(u: urllib.parse.SplitResult, head: dict[str, str], max_bytes: int, opener: Opener | None = None,
        seconds: float | None = None) -> tuple[int, http.client.HTTPMessage, bytes]:
    """One answer from an address that was checked. Of a refusal or a redirect, only the beginning is read."""
    host = u.hostname or ""
    conn = opener(host) if opener else _PinnedConnection(host, resolve(host))

    wire: list[socket.socket | None] = [None]  # kept here, as ``conn`` lets go of it when the other side closes after its answer

    def cut() -> None:
        if (sock := conn.sock or wire[0]) is not None:
            sock.shutdown(socket.SHUT_RDWR)
    try:
        with _deadline(cut, seconds):
            conn.request("GET", urllib.parse.urlunsplit(("", "", u.path or "/", u.query, "")),
                         headers={"user-agent": "DataGram-Pull/1", "accept-encoding": "identity", **head})
            wire[0] = conn.sock
            r = conn.getresponse()
            if r.status != 200:
                return r.status, r.headers, r.read(10_000)
            if (r.headers.get("content-encoding") or "identity").lower() != "identity":
                raise SourceError("The address sends compressed data, which is not supported")
            body = r.read(max_bytes + 1)
            if r.length and len(body) <= max_bytes:
                raise SourceError("The connection ended before the whole file arrived")
    except (OSError, http.client.HTTPException) as exc:
        raise SourceError("The server's certificate is not valid" if isinstance(exc, ssl.SSLCertVerificationError)
                          else f"Could not connect ({type(exc).__name__})") from exc
    finally:
        conn.close()
    if len(body) > max_bytes:
        raise SourceError(f"The file is larger than {max_bytes // (1024 * 1024)} MB")
    return r.status, r.headers, body


def fetch(url: str, token: str, max_bytes: int, opener: Opener | None = None) -> tuple[bytes, str]:
    """Download a file. The token goes only to the host the owner typed, never to a redirect."""
    first = check_url(url).hostname
    for _ in range(4):
        u = check_url(url)
        if u.hostname == "accounts.google.com":
            raise SourceError("Google asked for a sign-in. In the sheet, choose Share and set it to anyone with the link")
        status, head, body = get(u, {"authorization": f"Bearer {token}"} if token and u.hostname == first else {}, max_bytes, opener)
        if status in (301, 302, 303, 307, 308):
            url = urllib.parse.urljoin(url, head.get("location") or "")
            continue
        if status != 200:
            raise SourceError(f"The address answered {status}")
        kind = (head.get("content-type") or "").split(";")[0].strip().lower()
        if kind == "text/html":
            raise SourceError("The address answered with a web page, not a file")
        ext = os.path.splitext(u.path)[1].lower().lstrip(".")
        return body, _TYPES.get(kind) or (ext if ext in _TYPES.values() else "csv")
    raise SourceError("The address redirects too many times")


def read(c: Outside, secret: str, settings: Settings) -> tuple[bytes, str]:
    if isinstance(c, WebFile):
        return fetch(c.url, secret, settings.max_file_bytes)
    if isinstance(c, WebApi):
        from . import web_pages  # it builds on this module
        return web_pages.read(c, secret, settings)
    if isinstance(c, Bucket):
        from . import buckets  # it builds on this module
        return buckets.read(c, secret, settings)
    if isinstance(c, Mail):
        from . import mailbox  # it builds on this module
        return mailbox.read(c, secret, settings)
    if isinstance(c, Sftp):
        from . import sftp_files  # it builds on this module
        return sftp_files.read(c, secret, settings)
    if isinstance(c, Tally):
        from . import tally  # it builds on this module
        return tally.read(c, settings)
    if isinstance(c, Folder):
        from . import drop_folder  # it builds on this module
        return drop_folder.read(c, settings)
    if isinstance(c, Pushed):
        return as_csv(*c.table), "csv"
    names, rows = read_database(c, secret, settings.max_rows_per_file, settings.max_file_bytes)
    return as_csv(names, rows), "csv"


def look(c: Outside, secret: str, settings: Settings) -> dict:
    """What an owner sees before saving: the tables, or the columns and a few rows."""
    if isinstance(c, Database):
        if not c.table:
            from . import mysql  # it builds on this module
            return {"tables": mysql.tables(c, secret) if isinstance(c, MySQL) else tables(c, secret)}
        names, rows = read_database(c, secret, settings.max_rows_per_file, settings.max_file_bytes, sample=5)
        return {"columns": names, "rows": [[v[:200] for v in r] for r in rows]}
    if isinstance(c, WebApi):
        from . import web_pages  # it builds on this module
        return web_pages.look(c, secret, settings)
    if isinstance(c, Tally):
        from . import tally  # it builds on this module
        return tally.look(c, settings)
    if isinstance(c, Sftp) and not c.host_key:
        from . import sftp_files  # it builds on this module
        return {"host_keys": sftp_files.shown(c)}
    if isinstance(c, Folder) and not c.path:
        from . import drop_folder  # it builds on this module
        return {"names": drop_folder.names(settings)}
    body, fmt = read(c, secret, settings)
    t = _table(body, fmt, settings)
    seen = {"columns": t.columns, "rows": [[cell(r.get(n)) for n in t.columns] for r in t.rows[:5]]}
    return seen | {"file": c._file, "files": c._files} if isinstance(c, Bucket | Mail | Sftp | Folder) else seen


def cell(value: object) -> str:
    return "" if value is None else str(value)[:200]


def _table(body: bytes, fmt: str, settings: Settings, pages: bool = False, whole: bool = False):
    """The largest table in it. ``pages`` are the rows of a web API, which are the table that was asked for: not the lists inside
    them, such as order lines. A file says nothing about which one is meant. ``whole`` refuses a file of which a part cannot be read."""
    try:
        found = extract(fmt, body, f"pull.{fmt}", settings.max_rows_per_file, as_is=True)
    except ExtractionError as exc:
        raise SourceError(f"The file could not be read: {exc.message}") from exc
    if whole and found.needs_review:
        raise SourceError(". ".join([found.needs_review, *found.warnings]))
    if not found.tables:
        raise SourceError("The file holds no table")
    own = [t for t in found.tables if "[" not in t.part] if pages else []
    return max(own or found.tables, key=lambda t: len(t.rows))


# --------------------------------------------------------------------------- definitions
def _load(row, settings: Settings) -> tuple[Outside, str]:
    from .assistant import _fernet
    c = row["config"]
    config: Outside = {"postgres": Postgres, "mysql": MySQL, "push": Pushed, "api": WebApi, "bucket": Bucket, "mail": Mail,
                       "sftp": Sftp, "folder": Folder, "tally": Tally}.get(c["kind"], WebFile).model_validate(c)
    try:
        return config, _fernet(settings).decrypt(row["ciphertext"].encode()).decode()
    except InvalidToken as exc:
        raise SourceError("The saved password can no longer be read. Delete this source and add it again") from exc


def create(conn: Connection, settings: Settings | None, ws: str, name: str, config: Outside | Tables, secret: str,
           every: str | None, user: dict) -> str:
    """``settings`` hold the key for the password. A combined table has none, so it can be made without them."""
    from .assistant import _fernet
    s = T.data_sources
    if isinstance(config, Database) and not config.table:
        raise SourceError("Choose a table or view")
    if isinstance(config, Sftp) and not config.host_key:
        raise SourceError("Confirm the key of the server first")
    if isinstance(config, Tally):
        from . import tally  # it builds on this module
        if settings is None or not settings.tally:
            raise SourceError(tally.OFF)
        if not config.company:
            raise SourceError("Choose a company")
    if isinstance(config, Folder):
        from . import drop_folder  # it builds on this module
        if settings is None or not settings.folder:
            raise SourceError(drop_folder.OFF)
        if not config.path:
            raise SourceError("Say which file of the folder")
    names = list(conn.execute(sa.select(s.c.name).where(s.c.workspace_id == ws)).scalars())
    if len(names) >= MAX_PER_WORKSPACE:
        raise SourceError(f"A workspace can have at most {MAX_PER_WORKSPACE} sources")
    if name.casefold() in {n.casefold() for n in names}:
        raise SourceError(f"There is already a source called {name}")
    sid = T.new_id("src")
    conn.execute(s.insert().values(
        id=sid, workspace_id=ws, name=name, config=config.model_dump(mode="json", by_alias=True),
        ciphertext=_fernet(settings).encrypt(secret.encode()).decode() if settings else "", every=every, next_run_at=T.now(),
        accept_changes=False, failures=0, created_by=user["id"], created_at=T.now()))
    return sid


def pull_now(conn: Connection, ws: str, source_id: str, accept_changes: bool = False) -> None:
    conn.execute(T.data_sources.update().where(T.data_sources.c.workspace_id == ws, T.data_sources.c.id == source_id)
                 .values(next_run_at=T.now(), accept_changes=accept_changes, failures=0))


def schedule(conn: Connection, ws: str, source_id: str, every: str | None) -> None:
    conn.execute(T.data_sources.update().where(T.data_sources.c.workspace_id == ws, T.data_sources.c.id == source_id)
                 .values(every=every, failures=0, next_run_at=T.now() if every == ARRIVAL else _next(every)))


def _next(every: str | None, at: datetime | None = None) -> datetime | None:
    """When to run again by itself. What follows a change, or rows that are sent, is woken by them."""
    return (at or T.now()) + EVERY[every] if every in EVERY else None


# --------------------------------------------------------------------------- pulling
def _suspicious(old: dict | None, columns: list[str], rows: int) -> str | None:
    """Why this pull should not silently replace the last one."""
    if rows == 0:
        return "The source returned no rows"
    if old is None:
        return None
    if gone := [c for c in old["columns"] if c not in columns]:
        return f"The column {gone[0]} is missing" + (f", and {len(gone) - 1} more" if len(gone) > 1 else "")
    if rows * 2 < old["rows"]:
        return f"The number of rows fell from {old['rows']:,} to {rows:,}"
    return None


def pull_one(engine: Engine, store: ObjectStore, settings: Settings,
             reader: Callable[[Outside, str, Settings], tuple[bytes, str]] | None = None) -> str | None:
    """Run the next due pull. Returns the source id, or None when nothing is due."""
    from . import code_functions as CF
    from . import combine as X
    from . import intake as I
    from . import notices as NT
    from . import source_checks as K
    from . import source_reading as R
    s, r = T.data_sources, T.source_runs
    now = T.now()
    with engine.begin() as conn:
        living = sa.select(T.workspaces.c.id).where(T.workspaces.c.deleted_at.is_(None))
        row = conn.execute(sa.select(s).where(s.c.next_run_at <= now, s.c.workspace_id.in_(living)).order_by(s.c.next_run_at).limit(1)).mappings().first()
        # Claimed by moving the next pull forward: if this process dies, another one tries again later. An owner's yes to a
        # held pull is for this pull, so it is taken now, and a yes given while this one runs stays for the next.
        if row is None or not conn.execute(s.update().where(s.c.id == row["id"], s.c.next_run_at == row["next_run_at"])
                                           .values(next_run_at=now + LEASE, accept_changes=False)).rowcount:
            return None
        last = conn.execute(sa.select(r).where(r.c.source_id == row["id"], r.c.status == "loaded")
                            .order_by(r.c.started_at.desc()).limit(1)).mappings().first()
        before = conn.execute(sa.select(r.c.status).where(r.c.source_id == row["id"]).order_by(r.c.started_at.desc()).limit(1)).scalar()
        checks = K.of(conn, row["id"])
        own = CF.own_for_rows(conn, row["workspace_id"]) if checks else {}
    results: list[dict] = []
    out: dict = {"status": "failed", "message": "", "rows": None, "columns": [], "file_id": None}
    key = None
    job = ""
    passes = False
    feed: F.Feed | None = None
    records: list[dict] = []
    try:
        if row["config"]["kind"] == "tables":
            with engine.connect() as conn:
                in_use(conn, row, f"{row['name']}.csv", wait=True)
            got = X.obtain(engine, settings, row, X.Tables.model_validate(row["config"]))
        else:
            config, secret = _load(row, settings)
            if isinstance(config, Pushed | Folder):  # what has come would be forgotten, if this were a failure
                with engine.connect() as conn:
                    in_use(conn, row, f"{row['name']}.csv", wait=True)
                    if isinstance(config, Pushed):
                        I.fill(conn, row["id"], config)
            got = R.obtain(engine, store, settings, row, config, secret, reader or read)
            if isinstance(config, Bucket | Mail | Sftp | Folder) and config._file:
                got.message = ". ".join(filter(None, [f"Read {config._file}" if config._files == 1 else f"Read {config._files:,} files, the newest is {config._file}", got.message]))
            if isinstance(config, Tally) and config._left:
                got.message = ". ".join(filter(None, [f"{config._left:,} {'voucher' if config._left == 1 else 'vouchers'} without a readable number or amount left out", got.message]))
        body, fmt = got.body, got.fmt
        if row["config"]["kind"] in ("postgres", "mysql", "push") and fmt == "csv":  # these have no order of their own
            body = _like_the_last(engine, store, settings, row, body)
        t = _table(body, fmt, settings, row["config"]["kind"] == "api")
        out |= {"rows": len(t.rows), "columns": t.columns}
        old, columns, count = dict(last) if last else None, t.columns, len(t.rows)
        if old and got.promised is not None and t.rows:  # what new steps take away is wanted, what the source lost is not
            old, columns, count = {"columns": got.promised, "rows": old["rows"]}, got.columns or t.columns, got.source_rows or count
        why = None if row["accept_changes"] and t.rows else _suspicious(old, columns, count)
        results = K.of_pull(checks, t, own) if checks and t.rows else []
        stops, warns = K.told(results, "stop"), K.told(results, "warn")
        if stops and row["accept_changes"]:
            stops, warns = "", ". ".join(filter(None, [f"Loaded although a check failed: {stops}", warns]))
        why = why or stops or None
        with engine.begin() as conn:
            feed = F.of(conn, row["id"])
            if feed and got.made and (closed := X.closed_to_cashflow(feed.mapping, got.made.hidden)):
                why = closed
            if feed and not why:
                records, skipped = F.read_rows(row["id"], f"{row['name']}.{fmt}", feed, t.columns, t.rows, t.locations)
                why = None if row["accept_changes"] and records else F.suspicious(conn, row["workspace_id"], row["id"], records, skipped)
        if why:
            out |= {"status": "held", "message": why}
        else:
            fid = T.new_id("fil")
            name = f"{row['name']}.{fmt}"
            key = f"ws/{row['workspace_id']}/files/{fid}/{name}"
            store.write(key, body, "application/octet-stream")
            with engine.begin() as conn:
                R.still(conn, row, got)
                state, message, job = _register(conn, settings, row, fid, name, fmt, key, body, got.made)
                R.remember(conn, settings, row, got, fid if state == "loaded" else "")
            message = ". ".join(m for m in (message, got.message, warns) if m)
            out |= {"status": state, "message": message, "file_id": fid if state == "loaded" else None}
            if state == "loaded":
                key = None
            if feed:  # also when the file is the same: the last try may have stopped halfway
                with engine.begin() as conn:
                    F.C.lock(conn, row["workspace_id"])
                    same = F.of(conn, row["id"]) == feed  # unless an owner changed or stopped it meanwhile
                    closed = X.closed_to_cashflow(feed.mapping, X.hidden_columns(
                        got.made.columns, got.made.conditions, X.View.load(conn, row["workspace_id"]))) if got.made else None
                    did = "" if not same else closed or F.replace(conn, row["workspace_id"], row["id"], f"{row['name']}.{fmt}", records)
                if skipped and did and not closed:
                    did += f". Left out: {F.reasons(skipped)}"
                out["message"] = f"{message}. {did}" if message else did
    except X.NotYet:  # a table it reads, or its own last result, is still being loaded
        _let_go(store, key, row["id"])
        with engine.begin() as conn:
            again = I.not_yet(conn, row["id"], T.now()) if row["every"] == ARRIVAL and row["config"]["kind"] == "push" else T.now() + SOON
            conn.execute(s.update().where(s.c.id == row["id"], s.c.next_run_at == now + LEASE).values(next_run_at=again))
            if row["accept_changes"]:  # the owner's yes was not used, also if a change asked for another run meanwhile
                conn.execute(s.update().where(s.c.id == row["id"]).values(accept_changes=True))
        return None
    except R.ReadingChanged:
        out |= {"status": "unchanged", "message": "The steps were changed while this pull ran, so it was not loaded"}
    except (SourceError, WebhookError, F.FeedError, R.CleaningError) as exc:
        out["message"] = str(exc)
        passes = isinstance(exc, NotNow)
    except Exception as exc:
        log.exception("pull %s failed", row["id"])
        out["message"] = f"Something went wrong ({type(exc).__name__})"
        if out["status"] in ("loaded", "unchanged"):  # the file itself is safe
            out["message"] = f"CashFlow could not be updated ({type(exc).__name__}). The next pull tries again"
    _let_go(store, key, row["id"])
    failures = row["failures"] + 1 if out["status"] == "failed" else 0
    if passes:  # a file that is being written says nothing about the source
        failures = row["failures"]
    elif row["config"]["kind"] in ("tally", "folder"):  # closed on many evenings, or on a disk that is not plugged in: no reason to give up
        failures = min(failures, STOP_AFTER_FAILURES - 1)
    every = row["every"] if failures < STOP_AFTER_FAILURES else None
    with engine.begin() as conn:
        # Unless someone asked for another pull or changed the schedule meanwhile.
        conn.execute(s.update().where(s.c.id == row["id"], s.c.next_run_at == now + LEASE).values(
            next_run_at=T.now() + A_WHILE if passes else _next(every, now)))
        if conn.execute(s.update().where(s.c.id == row["id"]).values(
                failures=failures, every=every if failures else s.c.every)).rowcount:
            if out["file_id"]:  # the load can have given it the id of the version before. Written, so that one of the two waits
                j = T.jobs
                out["file_id"] = conn.execute(j.update().where(j.c.id == job).values(file_id=j.c.file_id).returning(j.c.file_id)).scalar() or out["file_id"]
            conn.execute(r.insert().values(id=T.new_id("run"), workspace_id=row["workspace_id"], source_id=row["id"],
                                           started_at=now, finished_at=T.now(), **jsonable(out)))
            new = K.remember(conn, checks, results) if results else set()
            if out["status"] in ("held", "failed") and out["status"] != before or any(results[i]["then"] == "warn" for i in new):
                NT.pulled(conn, row["workspace_id"], row["id"], row["name"], out["status"], out["message"])
            gone = conn.execute(sa.select(r.c.id).where(r.c.source_id == row["id"], r.c.status != "loaded")
                               .order_by(r.c.started_at.desc()).offset(KEEP_RUNS)).scalars().all()
            if gone:
                conn.execute(r.delete().where(r.c.id.in_(gone)))
            unwanted = []
            if row["config"]["kind"] == "push":
                I.sooner(conn, row["id"], T.now())
                unwanted = I.not_kept(conn, row["id"])
        else:
            unwanted = []
    for fid, key in unwanted:
        try:
            store.delete(key)
            with engine.begin() as conn:
                I.let_go(conn, fid)
        except Exception:
            log.warning("could not remove an old version of source %s", row["id"])
    if out["status"] == "failed":
        log.warning("pull %s failed: %s", row["id"], out["message"])
    return row["id"]


def _let_go(store: ObjectStore, key: str | None, source_id: str) -> None:
    """Removes the file that a pull wrote and did not use."""
    if key:
        try:
            store.delete(key)
        except Exception:
            log.warning("could not remove the unused file of pull %s", source_id)


def _like_the_last(engine: Engine, store: ObjectStore, settings: Settings, src, body: bytes) -> bytes:
    with engine.connect() as conn:
        last = in_use(conn, src, f"{src['name']}.csv")
    if last is None or not last.storage_key:
        return body
    try:
        return in_place(body, store.read(last.storage_key, settings.max_file_bytes))
    except (OSError, ValueError, csv.Error, StorageError):  # any order will do
        return body


def in_use(conn: Connection, src, name: str, wait: bool = False):
    """The file that holds the last pull of this source: the next one replaces it, also if it was another kind of file.

    A file of the same name that someone uploaded counts only if nothing pulled is in use any more."""
    f, r = T.files, T.source_runs
    pulled = sa.select(r.c.file_id).where(r.c.source_id == src["id"], r.c.status == "loaded")
    mine = [f.c.workspace_id == src["workspace_id"], sa.or_(f.c.filename == name, f.c.id.in_(pulled)),
            f.c.deleted_at.is_(None), f.c.duplicate_of.is_(None)]
    if conn.execute(sa.select(T.jobs.c.id).join(f, f.c.id == T.jobs.c.file_id).where(
            *mine, T.jobs.c.state.in_(ACTIVE_STATES))).first():
        if wait:
            from .combine import NotYet
            raise NotYet
        raise SourceError("The last pull is still being loaded")
    return conn.execute(sa.select(f.c.id, f.c.sha256, f.c.storage_key).where(
        *mine, f.c.status.in_(["COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_REVIEW"]))
        .order_by(sa.case((f.c.id.in_(pulled), 0), else_=1), f.c.created_at.desc())).first()


def _register(conn: Connection, settings: Settings, src, fid: str, name: str, fmt: str, key: str, body: bytes,
              made: Made | None = None) -> tuple[str, str, str]:
    """Queue the pulled file as the next version of the one before it. ('unchanged', why, '') when there is nothing to do."""
    from .combine import keep, same_as_before
    f, ws = T.files, src["workspace_id"]
    digest = hashlib.sha256(body).hexdigest()
    before = in_use(conn, src, name, wait=src["config"]["kind"] in ("tables", "push", "folder"))  # another worker may have been quicker
    if before and before.sha256 == digest and (made is None or same_as_before(conn, before.id, made)):
        if made:  # the same rows, perhaps made from newer records
            keep(conn, ws, src["id"], before.id, made)
        return "unchanged", "Nothing has changed since the last pull" if made is None else "The result is the same as last time", ""
    attached.in_turn(conn, ws)
    if attached.stored(conn, ws) + len(body) > settings.workspace_quota_bytes:
        raise SourceError("The workspace's storage is full. Delete old files to go on")
    now, jid = T.now(), T.new_id("job")
    conn.execute(f.insert().values(
        id=fid, workspace_id=ws, filename=name, format=fmt, content_type="application/octet-stream",
        size_bytes=len(body), declared_sha256=digest, sha256=digest, storage_key=key, status="QUEUED",
        supersedes=before.id if before else None, uploaded_by=src["created_by"], summary={}, created_at=now, updated_at=now))
    if made:
        keep(conn, ws, src["id"], fid, made)
    conn.execute(T.jobs.insert().values(id=jid, workspace_id=ws, file_id=fid, kind="ingest" if made else PULLED, state="QUEUED", attempts=0,
                                        max_attempts=3, cancel_requested=False, stats={}, created_at=now))
    conn.execute(T.job_events.insert().values(
        workspace_id=ws, file_id=fid, job_id=jid, state="QUEUED", created_at=now,
        message=f"{name}: {'made from other tables' if made else 'pulled from ' + src['name']}, queued for processing"[:500], detail={"source_id": src["id"], "sha256": digest}))
    return "loaded", "", jid


def last_pull(conn: Connection, store: ObjectStore, settings: Settings, ws: str, source_id: str):
    """The table of the last good pull, its file's name and its id. Read from storage, not from the source."""
    f, r = T.files, T.source_runs
    row = conn.execute(sa.select(f.c.id, f.c.storage_key, f.c.format, f.c.filename).select_from(r.join(f, f.c.id == r.c.file_id)).where(
        r.c.workspace_id == ws, r.c.source_id == source_id, r.c.status == "loaded", f.c.deleted_at.is_(None))
        .order_by(r.c.started_at.desc()).limit(1)).first()
    if row is None:
        raise SourceError("Pull this source once first")
    config = conn.execute(sa.select(T.data_sources.c.config).where(T.data_sources.c.id == source_id)).scalar() or {}
    return row.filename, _table(store.read(row.storage_key, settings.max_file_bytes), row.format, settings, config.get("kind") == "api"), row.id


def overview(conn: Connection, ws: str) -> list[dict]:
    """Every source with its recent pulls. The password is never part of it."""
    from . import intake  # it builds on this module
    s, r = T.data_sources, T.source_runs
    rows = conn.execute(sa.select(s).where(s.c.workspace_id == ws).order_by(s.c.created_at)).mappings().all()
    feeds = {f.source_id: f for f in conn.execute(sa.select(T.cashflow_feeds).where(T.cashflow_feeds.c.workspace_id == ws))}
    d = T.source_readings
    readings = {x.source_id: x for x in conn.execute(sa.select(d.c.source_id, d.c.reading, d.c.whole_at).where(d.c.workspace_id == ws))
                if x.reading["steps"] or x.reading["key"]}
    checks = {x.source_id: x for x in conn.execute(sa.select(T.source_checks).where(T.source_checks.c.workspace_id == ws))}
    sent = intake.tables(conn, ws)
    out = []
    for x in rows:
        reading = readings.get(x["id"])
        feed = feeds.get(x["id"])
        runs = conn.execute(sa.select(r).where(r.c.source_id == x["id"]).order_by(r.c.started_at.desc()).limit(10)).mappings().all()
        config = {k: v for k, v in x["config"].items() if k != "ca_certificate"}
        out.append({"id": x["id"], "name": x["name"], "config": config, "every": x["every"], "next_run_at": x["next_run_at"],
                    "sent": sent.get(x["id"]),
                    "cashflow": {"record_type": feed.record_type, "mapping": feed.mapping} if feed else None,
                    "reading": {**reading.reading, "read_whole_at": reading.whole_at} if reading else None,
                    "checks": {"count": len(c.checks), "broken": sum(not y["ok"] for y in c.results or []), "checked_at": c.checked_at} if (c := checks.get(x["id"])) else None,
                    "stopped": x["failures"] >= STOP_AFTER_FAILURES,
                    "runs": [{k: v for k, v in dict(u).items() if k not in ("workspace_id", "source_id")} for u in runs]})
    return json.loads(json.dumps(jsonable(out)))
