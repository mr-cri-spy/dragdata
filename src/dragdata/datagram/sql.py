"""Read-only SQL over the objects: one table for each object type, interface and link type.

The query never reaches the database that holds the workspace. It runs in an empty SQLite database in memory that is made
for this one question. First the query is only prepared, which says exactly which tables and columns it reads. Then those
are filled by the code that also finds the objects of a metric, so a formula gives the same value everywhere and a
property that is hidden from the reader is not there at all. Nothing but reading is allowed, and time, rows and text are
limited.

SQLite does arithmetic on numbers with 15 digits, where 0.1 + 0.2 is not quite 0.3, and 1/2 is 0. Sums and averages are
worked out exactly here (but not over a window), whole numbers divide like others, and results are rounded to those 15 digits.
"""
from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from typing import Any, Self

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.engine import Connection

from . import db as T
from . import explore as E
from . import formulas as F
from . import graphops as G
from . import interfaces as I
from . import linked as L
from . import measures as M
from .actions import WIDE, ActionError, Scalar, _number, _Strict
from .visibility import EVERYTHING, View

MAX_QUERY, MAX_READ, SECONDS = 10_000, 200_000, 5.0
READ_SECONDS = 10.0  # to fill the tables, before the query itself runs
MAX_ROWS, MAX_CHARS = 1_000, 2_000_000  # of a result that is shown
TOO_LONG = "Reading the objects took longer than {:.0f} seconds and was stopped. Ask for fewer tables or formulas"
LONGEST = 200_000  # characters in one value while the query runs, so that no single step takes long
DIGITS = 15
# Quoted text and comments are passed over. A name in "double quotes" becomes one in `backquotes`: for a name that does
# not exist SQLite would otherwise take "Phone" as the text Phone, and answer with that.
_QUOTED = re.compile(r"""'(?:[^']|'')*'|--[^\n]*|/\*.*?(?:\*/|\Z)|`(?:[^`]|``)*`|\[[^\]]*\]|"((?:[^"]|"")*)\"""", re.S)
# a / b becomes a * 1.0 / b, which means the same wherever it stands, as * and / are worked out from left to right.
_REWRITTEN = re.compile(_QUOTED.pattern + "|/", re.S)
# What is put into a query has a comment in it, to be found again in the name of a column that is called like its text.
_DIVIDE, _OPEN, _CLOSE = "* 1.0 /*~*//", "/*~*/_checked(", "/*~*/)"
MAX_NAME = 40  # of an input
_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_WORDS = frozenset("""ABORT ADD ALL ALTER ANALYZE AND AS ASC BETWEEN BY CASE CHECK COLLATE COLUMN COMMIT CONSTRAINT CREATE CROSS
    CURRENT_DATE CURRENT_TIME CURRENT_TIMESTAMP DEFAULT DELETE DESC DISTINCT DROP ELSE END ESCAPE EXCEPT EXISTS FILTER FOR FOREIGN
    FROM FULL GLOB GROUP HAVING IN INDEX INNER INSERT INTERSECT INTO IS ISNULL JOIN LEFT LIKE LIMIT MATCH NATURAL NOT NOTNULL NULL
    OFFSET ON OR ORDER OUTER OVER PRIMARY REFERENCES REGEXP REPLACE RETURNING RIGHT SELECT SET TABLE THEN TO TRANSACTION TRIGGER
    UNION UNIQUE UPDATE USING VALUES VIEW VIRTUAL WHEN WHERE WINDOW WITH""".split())
_KINDS = {F.NUMBER: "REAL", F.YESNO: "INTEGER"}


class SqlBody(_Strict):
    query: str = Field(min_length=1, max_length=MAX_QUERY)
    inputs: dict[str, Scalar] = Field(default_factory=dict, max_length=50)  # the values of :names in the query


@dataclass
class Column:
    name: str
    type: str | None
    prop: str | None = None  # the property or formula it holds, or None for one that every table has
    formula: bool = False

    @property
    def kind(self) -> str:
        return F._KIND.get(self.type or "", F.TEXT) if self.prop else F.TEXT


@dataclass
class Table:
    name: str
    kind: str  # "type", "interface" or "link"
    id: str
    columns: list[Column]
    about: I.Target | None = field(default=None, repr=False)
    ends: tuple[str, str] | None = None  # of a link: the tables that from_id and to_id lead to


def _quote(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _for_sqlite(query: str) -> str:
    return _REWRITTEN.sub(lambda m: _DIVIDE if m[0] == "/" else m[0] if m[1] is None else _quote(m[1].replace('""', '"')), query)


def written(name: str) -> str:
    """A name as a person writes it in a query."""
    return name if _PLAIN.fullmatch(name) and name.upper() not in _WORDS else '"' + name.replace('"', '""') + '"'


def _free(name: str, taken: set[str]) -> str:
    """``name``, or with a number after it if there is one already. Capitals make no difference in SQL."""
    out, n = name, 1
    while out.casefold() in taken:
        n += 1
        out = f"{name}_{n}"
    taken.add(out.casefold())
    return out


# --------------------------------------------------------------------------- what can be asked
def columns(kind: str, props: list[tuple[str, str | None, bool]]) -> list[Column]:
    """The columns of a type or an interface, for its properties: each a name, a type, and whether it is a formula."""
    names = {"rowid", "oid", "_rowid_"}  # SQLite's own
    out = [Column(_free(n, names), "text") for n in ("_id", "_title", *(["_type"] if kind == "interface" else []))]
    return out + [Column(_free(name, names), type_, name, formula) for name, type_, formula in props]


def tables(conn: Connection, ws: str, view: View) -> list[Table]:
    """Everything this reader can ask about. What is hidden from them is not on the list."""
    types = {i: t for i, t in sorted(G._type_map(conn, ws).items(), key=lambda t: t[1]["name"].casefold()) if t["status"] != "rejected"}
    taken: set[str] = {"sqlite_master", "sqlite_schema", "sqlite_temp_master", "sqlite_temp_schema"}
    out: list[Table] = []
    for kind, ids in (("type", list(types)), ("interface", [i["id"] for i in I.list_interfaces(conn, ws) if i["problem"] is None])):
        for ident in ids:
            about = F.target(conn, ws, ident)
            if about is None:
                continue
            ready = about.calculated.ready if about.calculated else {}
            # Named before the hidden ones are left out, so that a name never means one column to one reader and another to the next.
            every = columns(kind, [(p["name"], p.get("type"), p["name"] in ready) for p in E._seen(about, EVERYTHING)])
            seen = [c for c in every if c.prop is None or not about.hides(view, c.prop)]
            out.append(Table(_free(_safe(about.name), taken), kind, ident, seen, about))
    named = {t.id: t.name for t in out}
    for lt in sorted(G._link_type_map(conn, ws).values(), key=lambda x: (x["name"].casefold(), x["id"])):
        a, b = lt["source_type_id"], lt["target_type_id"]
        if lt["status"] != "rejected" and a in named and b in named:
            # A link that came from a column is called "Invoice → Customer". One that a person made has a name of its own.
            between = "to" if lt["name"].casefold() == f"{types[a]['name']} → {types[b]['name']}".casefold() else lt["name"]
            name = _free(_safe("_".join(re.sub(r"\W+", "_", w).strip("_") for w in (named[a], between, named[b]))), taken)
            out.append(Table(name, "link", lt["id"], [Column("from_id", "text"), Column("to_id", "text")], ends=(named[a], named[b])))
    return out


def _safe(name: str) -> str:
    return "_" + name if name.casefold().startswith("sqlite_") else name


def listed(conn: Connection, ws: str, view: View) -> list[dict]:
    return [{"name": t.name, "write": written(t.name), "kind": t.kind,
             **({"from": t.ends[0], "to": t.ends[1]} if t.ends else {}),
             "columns": [{"name": c.name, "write": written(c.name), "type": c.type, **({"formula": True} if c.formula else {})} for c in t.columns]}
            for t in tables(conn, ws, view)]


# --------------------------------------------------------------------------- numbers
# None of these is a window function in Python. SQLite asks for the value of a window that no row is in yet, and Python's sqlite3
# then ends the whole process, which nothing here could catch.
class _Sum:
    """``sum`` and ``avg`` without the small errors of adding fractions."""
    mean = False

    def __init__(self) -> None:
        self.total, self.n = Decimal(0), 0

    def step(self, v: Any) -> None:
        if v is None:
            return
        n = _number(format(v, f".{DIGITS}g") if isinstance(v, float) else v)
        if n is None:
            raise ValueError
        with localcontext(WIDE):
            self.total += n
        self.n += 1

    def finalize(self) -> float | None:
        if not self.n:
            return None
        with localcontext(WIDE):
            return float(self.total / self.n if self.mean else self.total)


class _Avg(_Sum):
    mean = True


def _checked(v: Any) -> Any:
    """A number for SQLite's own ``sum``, which would take a text as 0."""
    if v is None or isinstance(v, (int, float)):
        return v
    n = _number(v)
    if n is None:
        raise ValueError
    return float(n)


def _with_checks(query: str) -> str:
    """The query with ``_checked`` around what each ``sum`` and ``avg`` adds up."""
    plain = _QUOTED.sub(lambda m: (" " if m[0][:2] in ("--", "/*") else "x") * len(m[0]), query)
    put: list[tuple[int, str]] = []
    for m in re.finditer(r"\b(?:sum|avg)\s*\(\s*(?:(?:distinct|all)\b)?", plain, re.I):
        depth, end = 1, m.end()
        while end < len(plain) and depth:
            depth += {"(": 1, ")": -1}.get(plain[end], 0)
            end += 1
        if not depth:
            put += [(m.end(), _OPEN), (end - 1, _CLOSE)]
    for at, text in sorted(put, reverse=True):
        query = query[:at] + text + query[at:]
    return query


def _shown(v: Any) -> Any:
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return None
        v = float(format(v, f".{DIGITS}g"))
        return int(v) if v.is_integer() and abs(v) < 10 ** DIGITS else v
    if isinstance(v, int) and abs(v) >= 2 ** 53:
        return str(v)  # a browser would change its last digits
    return v.hex() if isinstance(v, bytes) else v


class _Inputs(dict):
    """The values of a query's inputs. SQLite asks for each one by its name, so the ones that are missing are found exactly."""

    def __init__(self, given: dict[str, Scalar]):
        if (long := next((k for k, v in given.items() if isinstance(v, int) and abs(v) >= 10 ** DIGITS), None)) is not None:
            raise ActionError(f":{long} has more than {DIGITS} digits. Give it as text")
        # A number is a number, with or without a fraction. LIMIT takes 10.0 for 10.
        super().__init__({k: float(v) if isinstance(v, int) and not isinstance(v, bool) else v for k, v in given.items()})
        self.missing: list[str] = []

    def __missing__(self, name: str) -> None:
        self.missing.append(name)


# --------------------------------------------------------------------------- one question
class Sandbox:
    """An empty SQLite database with a reader's tables, in which a query can be prepared but finds nothing."""

    seconds: float | None = None  # for reading and for running, instead of the usual limits: for a query that others wait for

    def __init__(self, known: list[Table]):
        self.known = {t.name: t for t in known}
        self._open()

    def _open(self, windows: bool = False) -> None:
        self.windows = windows
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        try:
            self.db.execute("PRAGMA temp_store = FILE")  # sorting much does not fill the memory
            for t in self.known.values():
                self._create(t, {c.name: _KINDS.get(c.kind, "TEXT") for c in t.columns})
            if windows:
                self.db.create_function("_checked", 1, _checked, deterministic=True)
            else:
                self.db.create_aggregate("sum", 1, _Sum)
                self.db.create_aggregate("avg", 1, _Avg)
        except BaseException:
            self.close()
            raise

    def _ready(self, query: str) -> str:
        query = _for_sqlite(query)
        return _with_checks(query) if self.windows else query

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self.db.close()

    def _create(self, t: Table, kinds: dict[str, str]) -> None:
        self.db.execute(f"CREATE TABLE {_quote(t.name)} ({', '.join(f'{_quote(c.name)} {kinds[c.name]}' for c in t.columns)})")

    # ------------------------------------------------------------------ what it reads
    def reads(self, query: str) -> tuple[dict[str, set[str]], list[str]]:
        """The tables and columns that a query reads, and the names of its inputs. A column "" is only the rows of a table."""
        try:
            return self._read_by(query)
        except ActionError as exc:
            if self.windows or "as a window function" not in str(exc):
                raise
        self.close()
        self._open(windows=True)
        return self._read_by(query)

    def _read_by(self, query: str) -> tuple[dict[str, set[str]], list[str]]:
        found: dict[str, set[str]] = {}
        inputs = _Inputs({})

        def seen(table: str, column: str) -> None:
            found.setdefault(table, set()).add(column)
        self._guard(seen)
        self._run("EXPLAIN " + self._ready(query), inputs).close()  # prepares it, and lists the steps without taking them
        self.db.set_authorizer(None)
        names = list(dict.fromkeys(inputs.missing))  # SQLite asks again for ``@a`` after ``:a``
        if odd := next((n for n in names if not _PLAIN.fullmatch(n) or len(n) > MAX_NAME), None):
            raise ActionError(f"An input is a colon with a name of at most {MAX_NAME} letters, such as :since, and not {odd[:60]}")
        return found, names

    def width(self, query: str) -> int:
        """How many columns the answer has."""
        _, asks = self.reads(query)  # says why if it cannot be read, and opens the kind of database it needs
        self._guard()
        cur = self._run(self._ready(query), _Inputs(dict.fromkeys(asks, 1)))  # the tables are empty
        n = len(cur.description or [])
        cur.close()
        return n

    def _guard(self, seen: Any = lambda table, column: None) -> None:
        """Only reading, and only the tables of the list."""
        columns = {t.name: {c.name for c in t.columns} for t in self.known.values()}
        # SQLite says a table's name as it is, but as the query wrote it when no column is read, as in count(*).
        real = {name.casefold(): name for name in columns}

        def allowed(action: int, a: str | None, b: str | None, *_: Any) -> int:
            if action == sqlite3.SQLITE_READ:
                a = real.get((a or "").casefold(), a)
                if a in columns and (not b or b in columns[a]):
                    seen(a, b or "")
                    return sqlite3.SQLITE_OK
                return sqlite3.SQLITE_DENY if b else sqlite3.SQLITE_OK  # without a column it is a name that the query made itself
            if action == sqlite3.SQLITE_FUNCTION:
                return sqlite3.SQLITE_DENY if (b or "").casefold() == "load_extension" else sqlite3.SQLITE_OK
            return sqlite3.SQLITE_OK if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE) else sqlite3.SQLITE_DENY
        self.db.set_authorizer(allowed)

    # ------------------------------------------------------------------ running it
    def _run(self, query: str, inputs: dict[str, Scalar]) -> sqlite3.Cursor:
        until = time.monotonic() + (self.seconds or SECONDS)
        self.db.set_progress_handler(lambda: time.monotonic() > until, 5_000)
        try:
            return self.db.execute(query, inputs)
        except (sqlite3.Error, sqlite3.Warning, ValueError, OverflowError) as exc:
            raise ActionError(self._why(exc)) from exc

    def _why(self, exc: Exception) -> str:
        text = str(exc)
        if "interrupted" in text:
            return f"This took longer than {self.seconds or SECONDS:.0f} seconds and was stopped. Check that every joined table has its ON"
        if "user-defined aggregate" in text or "user-defined function" in text:
            return "sum and avg need numbers, and this column has text"
        if "too big" in text:
            return f"The query makes a text of more than {LONGEST:,} characters"
        if "has no name" in text:
            return "Give each input a name, such as :since, instead of a question mark"
        if "one statement" in text:
            return "Write one query at a time"
        if any(w in text for w in ("not authorized", "authorization denied", "prohibited")):
            return "Only SELECT on the tables of the list is allowed. Nothing can be changed here"
        if m := re.search(r'near "(\w+)": syntax error', text):
            name = next((n for t in self.known.values() for n in (t.name, *(c.name for c in t.columns)) if n.casefold() == m[1].casefold()), None)
            if name and written(name) != name:
                return f"{m[1]} is also a word of SQL. Write the name in double quotes: {written(name)}"
        if "no such table" in text:
            return f"{text[:1].upper()}{text[1:]}. There are: {', '.join(written(t.name) for t in self.known.values()) or 'none yet'}"[:1_000]
        if m := re.search(r"no such column: (.+)", text):
            return f"There is no column {m[1]}. Text goes in single quotes, the names are on the list of tables, and two kinds of objects are joined over a link table"
        return f"The query could not be read: {text}"


class Question(Sandbox):
    """A query with everything it reads. Making it needs the workspace's database, ``answer`` does not."""

    def __init__(self, conn: Connection, ws: str, query: str, view: View, inputs: dict[str, Scalar] | None = None, seconds: float | None = None):
        self.seconds = seconds
        self.query, self.inputs = query, _Inputs(inputs or {})
        self.name = ""  # of a saved one
        super().__init__(tables(conn, ws, view))
        self.notes: list[str] = []
        try:
            reads, asks = self.reads(query)
            self.used = reads
            if left := [n for n in asks if n not in self.inputs]:
                raise ActionError(f"Give a value for {', '.join(':' + n for n in left)}")
            self.until = time.monotonic() + (seconds or READ_SECONDS)
            with self._no_longer(conn):
                self._small_enough(conn, ws, reads)
            for name, columns in reads.items():
                with self._no_longer(conn):
                    self._fill(conn, ws, self.known[name], columns)
        except BaseException:
            self.close()
            raise

    # ------------------------------------------------------------------ filling the tables
    def _small_enough(self, conn: Connection, ws: str, reads: dict[str, set[str]]) -> None:
        o, k = T.objects.c, T.links.c
        links: Counter = Counter()
        types: Counter = Counter()  # how often each is read
        for name, columns in reads.items():
            t = self.known[name]
            if t.about is None:
                links[t.id] += 1
                continue
            types.update(t.about.type_ids)
            if t.about.calculated:
                for way in L.read_for(t.about.calculated, M.worked_out(t.about.calculated, {c.prop for c in t.columns if c.prop and c.name in columns})):
                    links[way.link_type_id] += 1
                    types[way.type_id] += 1
        n = sum(times[ident] * found for times, q in (
            (links, sa.select(k.link_type_id, sa.func.count()).where(k.workspace_id == ws, k.link_type_id.in_(links), k.status == "active").group_by(k.link_type_id)),
            (types, sa.select(o.object_type_id, sa.func.count()).where(o.workspace_id == ws, o.object_type_id.in_(types), o.status == "active").group_by(o.object_type_id)))
            for ident, found in conn.execute(q))
        if n > MAX_READ:
            raise ActionError(f"This reads {n:,} objects and links, with those its formulas add up, and at most {MAX_READ:,} can be read at once. Use a metric or the Explore page")

    def _fill(self, conn: Connection, ws: str, t: Table, read: set[str]) -> None:
        wanted = [c for c in t.columns if c.name in read]
        if t.about is None:
            rows = [list(r) for r in self._in_time(_pairs(conn, ws, t.id))]
            wanted = t.columns
        else:
            d = M.MeasureDefinition(kind="metric", name="asked", title="Asked", object_type_id=t.id)
            types = G._type_map(conn, ws)
            left_out: Counter = Counter()
            rows = [[o.id if c.name == "_id" else o.title if c.name == "_title" else types[o.object_type_id]["name"] if c.prop is None
                     else props.get(c.prop) for c in wanted]
                    for o, props in self._in_time(M._matching(conn, ws, d, t.about, left_out, also=[c.prop for c in wanted if c.formula and c.prop]))]
            if n := left_out["referenced_only"]:
                self.notes.append(f"{t.name} leaves out {n:,} that other records only refer to, so nothing is known about them")
        kinds = {c.name: _KINDS.get(c.kind, "TEXT") for c in t.columns}
        for i, c in enumerate(wanted):
            if t.about:
                kinds[c.name] = self._convert(t, c, rows, i)
        if any(kinds[c.name] != _KINDS.get(c.kind, "TEXT") for c in wanted):
            self.db.execute(f"DROP TABLE {_quote(t.name)}")
            self._create(t, kinds)
        # A table of which nothing but the number of rows is read has no column to fill.
        names = ", ".join(_quote(c.name) for c in wanted or t.columns[:1])
        self.db.execute("BEGIN")
        self.db.executemany(f"INSERT INTO {_quote(t.name)} ({names}) VALUES ({', '.join('?' * len(wanted or t.columns[:1]))})",
                            rows if wanted else ([None] for _ in rows))
        self.db.execute("COMMIT")

    @contextmanager
    def _no_longer(self, conn: Connection) -> Iterator[None]:
        """Let PostgreSQL stop a statement when the time is up. What else is asked over ``conn`` goes on as before."""
        if conn.dialect.name != "postgresql":
            yield
            return
        limit = sa.text("SELECT set_config('statement_timeout', :to, true)")
        try:
            with conn.begin_nested():
                before = conn.execute(sa.text("SELECT current_setting('statement_timeout')")).scalar()
                conn.execute(limit, {"to": str(max(1, int((self.until - time.monotonic()) * 1_000)))})
                yield
                conn.execute(limit, {"to": before})
        except sa.exc.OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) != "57014":  # stopped
                raise
            raise ActionError(TOO_LONG.format(self.seconds or READ_SECONDS)) from exc

    def _in_time(self, rows: Iterator[Any]) -> Iterator[Any]:
        for i, r in enumerate(rows):
            if i % 500 == 0 and time.monotonic() > self.until:
                raise ActionError(TOO_LONG.format(self.seconds or READ_SECONDS))
            yield r

    def _convert(self, t: Table, c: Column, rows: list[list], i: int) -> str:
        """Make the values of one column ready, and say what kind of column it must be."""
        if c.kind not in _KINDS:
            for r in rows:
                v = r[i]
                v = (F._typed(F.TEXT, v) or v) if isinstance(v, list) else v
                r[i] = None if v is None or v == "" else v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
            return "TEXT"
        read = [F._typed(c.kind, r[i]) for r in rows]
        if bad := sum(v is None and r[i] not in (None, "") for v, r in zip(read, rows)):
            self.notes.append(f"{t.name}.{c.name} is empty for {bad:,} because the value is not a {'number' if c.kind == F.NUMBER else 'yes or no'}")
        long = c.kind == F.NUMBER and any(v is not None and not E._exact(str(v)) for v in read)
        if long:
            self.notes.append(f"{t.name}.{c.name} is kept as text, because it has numbers of more than {DIGITS} digits. "
                              f"To compare it as a number, write CAST({written(c.name)} AS REAL)")
        for r, v in zip(rows, read):
            r[i] = None if v is None else format(v, "f") if long else float(v) if c.kind == F.NUMBER else int(v)
        return "TEXT" if long else _KINDS[c.kind]

    # ------------------------------------------------------------------ the answer
    def answer(self, rows: int = MAX_ROWS, chars: int = MAX_CHARS) -> dict:
        found, more, size = [], False, 0
        self.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LONGEST)
        self._guard()
        cur = self._run(self._ready(self.query), self.inputs)
        columns = [d[0].replace(_DIVIDE, "/").replace(_OPEN, "").replace(_CLOSE, "") for d in cur.description or []]
        for row in self._each(cur):
            size += sum(len(v) if isinstance(v, (str, bytes)) else 8 for v in row)
            if len(found) == rows or size > chars:
                more = True
                break
            found.append([_shown(v) for v in row])
        cur.close()
        return {"columns": columns, "rows": found, "more": more, "notes": self.notes}

    def _each(self, cur: sqlite3.Cursor) -> Iterator[tuple]:
        try:
            yield from cur
        except (sqlite3.Error, ValueError) as exc:
            raise ActionError(self._why(exc)) from exc


def _pairs(conn: Connection, ws: str, link_type_id: str) -> Iterator[Any]:
    k, a, b = T.links.c, T.objects.alias("a"), T.objects.alias("b")
    return iter(conn.execute(sa.select(k.source_id, k.target_id).distinct().join(a, a.c.id == k.source_id).join(b, b.c.id == k.target_id).where(
        k.workspace_id == ws, k.link_type_id == link_type_id, k.status == "active", a.c.status == "active", b.c.status == "active")))


def as_csv(found: dict) -> str:
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([E._cell(c) for c in found["columns"]])
    w.writerows([E._cell(v) for v in r] for r in found["rows"])
    return out.getvalue()
