"""Combined tables: a new table made from tables that are already loaded, without code or with a step in code.

An owner picks a table and adds steps: the cleaning steps of ``cleaning.py``, plus joining another table, adding the rows
of another one, and totals for each group. The result is saved as a file and loaded like a pull, so everything that works
for a table works for it too. It is made again when a table it reads changes, on a schedule, or by hand.

* **Every row knows where it came from.** Each result row carries the records it was made from through every step.
* **Nothing is counted twice by accident.** A join where a row meets several rows stops, unless the owner allowed it.
* **Hidden stays hidden.** Each column remembers the properties it was worked out from, and ``visibility.py`` hides it from
  whoever may not see one of those. A condition on a hidden property covers every column, because the rows that are left
  say something about it.

Plain Python, not a query engine: for the 50,000 rows a file can have it was faster than DuckDB and took a sixth of the
memory, and it needs no second dialect to keep safe.
"""
from __future__ import annotations

import gzip
import json
import re
import threading
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.engine import Connection, Engine

from . import cleaning as C
from . import db as T
from . import profiling as P
from . import small_python as SP
from .actions import _Strict
from .cleaning import Column
from .config import Settings
from .discovery import TablePlan, plan_table, property_name
from .formulas import DATE, NUMBER, TEXT, YESNO, FormulaError, say
from .near_names import Names
from .pipeline import ACTIVE_STATES, type_id_for
from .sources import SourceError, as_written
from .visibility import View, current_names, hidden_columns

MAX_STEPS = 30
MAX_ROWS_READ = 150_000  # of all tables together, so that the server's memory is enough
MAX_NEAR = 10_000  # different names of one join that are looked for among names written nearly alike, about 10 seconds
MAX_SPREAD = 2_000_000  # source rows that the rows of one join may carry together
FROM = "\x00from"  # where a row carries its origins. No column can have this name
_KINDS = {"integer": NUMBER, "decimal": NUMBER, "date": DATE, "datetime": DATE, "boolean": YESNO}
_READ = ("COMPLETED", "PARTIALLY_COMPLETED", "NEEDS_REVIEW")
MAX_PAIRS = 50  # that the preview shows
_one_at_a_time = threading.Lock()
Pair = tuple[str, str]  # object type id, property
Every = Literal["change", "hour", "day", "week"] | None  # when a table is made again; None is only by hand


class CombineError(SourceError):
    pass


class NotYet(Exception):
    """A table this needs is being loaded right now."""


LOADING = "One of the tables is being loaded. Try again in a moment"


# --------------------------------------------------------------------------- what an owner defines
class Ref(_Strict):
    """A table, by its file. A newer version of the file is used as soon as it is loaded."""
    file: str = Field(min_length=1, max_length=300)
    part: str = Field(default="", max_length=200)  # the sheet, where a file has several


class On(_Strict):
    left: Column
    right: Column
    nearly: bool = False  # names that are written nearly alike count as the same


class Join(_Strict):
    """Bring in columns of another table, for the rows whose values are the same."""
    op: Literal["join"]
    table: Ref
    on: list[On] = Field(min_length=1, max_length=5)
    keep: Literal["all", "matched", "unmatched"] = "all"
    take: list[Column] = Field(default_factory=list, max_length=500)
    prefix: str = Field(default="", max_length=60, pattern=r"^[^\x00-\x1f]*$")
    several: bool = False  # a row may meet several rows, and is then repeated
    how: str = Field(default="", max_length=120, pattern=r"^[^\x00-\x1f]*$")  # a column that says how each row was matched

    @model_validator(mode="after")
    def _nothing_to_take(self) -> Join:
        if self.keep == "unmatched" and self.take:
            raise ValueError("Rows without a match have nothing to take from the other table")
        if self.keep == "all" and not self.take:
            raise ValueError("Choose at least one column to bring in")
        near = sum(p.nearly for p in self.on)
        if near > 1:
            raise ValueError("Only one pair of columns can be nearly the same")
        if self.how and (not near or self.keep == "unmatched"):
            raise ValueError("Only a join on nearly the same names says how each row was matched")
        return self


class Append(_Strict):
    """The rows of another table below these. Columns go by their name."""
    op: Literal["append"]
    table: Ref


class Total(_Strict):
    column: Column
    how: Literal["count", "sum", "average", "smallest", "largest", "different"]
    of: str = Field(default="", max_length=120)

    @model_validator(mode="after")
    def _of(self) -> Total:
        if self.how != "count" and not self.of:
            raise ValueError("Choose the column to work out")
        return self


class Group(_Strict):
    """One row for each combination of values, with totals."""
    op: Literal["group"]
    by: list[Column] = Field(default_factory=list, max_length=20)  # empty: one row for everything
    totals: list[Total] = Field(min_length=1, max_length=50)


class InCode(_Strict):
    """What the other steps cannot say: a function that takes whole tables and gives the rows of the result."""
    op: Literal["code"]
    code: str = Field(min_length=1, max_length=SP.MAX_TABLE_CODE)
    tables: list[Ref] = Field(default_factory=list, max_length=SP.MAX_INPUTS - 1)  # for its inputs after the first, in their order


Step = Annotated[C.Keep | C.Calculate | C.Tidy | C.Replace | C.Fill | C.Rename | C.Drop | C.Unique | Join | Append | Group | InCode,
                 Field(discriminator="op")]


class Tables(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["tables"] = "tables"
    table: Ref
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)

    def reads(self) -> list[Ref]:
        return [self.table, *(s.table for s in self.steps if isinstance(s, (Join, Append))),
                *(t for s in self.steps if isinstance(s, InCode) for t in s.tables)]


# --------------------------------------------------------------------------- reading the tables
@dataclass(frozen=True)
class Origin:
    """What a column was worked out from. ``same`` is set while it still holds the values of one property as they were."""
    reads: frozenset[Pair] = frozenset()
    same: Pair | None = None

    def changed(self, more: Iterable[Pair] = ()) -> Origin:
        return Origin(self.reads | frozenset(more))


@dataclass
class Loaded:
    columns: list[str]
    rows: list[dict[str, Any]]
    kinds: dict[str, C.Kind]
    origins: dict[str, Origin]
    conditions: frozenset[Pair] = frozenset()  # of a table that was made from others: what decided which rows it has


def find(conn: Connection, ws: str, ref: Ref) -> Any:
    """The table as it is in use now. Raises ``NotYet`` while a newer version of its file is being loaded."""
    f, d = T.files.c, T.datasets.c
    here = [f.workspace_id == ws, f.filename == ref.file, f.deleted_at.is_(None), f.duplicate_of.is_(None)]
    if conn.execute(sa.select(T.jobs.c.id).join(T.files, f.id == T.jobs.c.file_id).where(
            *here, T.jobs.c.state.in_(ACTIVE_STATES))).first():
        raise NotYet
    file = conn.execute(sa.select(f.id).where(*here, f.status.in_(_READ)).order_by(f.created_at.desc())).scalar()
    found = conn.execute(sa.select(d.id, d.file_id, d.name, d.source_part, d.columns, d.profile, d.row_count, d.object_type_id).where(
        d.file_id == file, d.kind == "table").order_by(d.created_at, d.id)).all() if file else []
    for r in found:
        if r.source_part == ref.part or (len(found) == 1 and not ref.part):
            return r
    raise CombineError(f"There is no table {ref.file}" + (f", {ref.part}" if ref.part and found else ""))


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, float):
        return format(Decimal(repr(v)), "f") if v == v and abs(v) != float("inf") else ""
    return json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)


def _properties(conn: Connection, table: Any) -> dict[str, Pair]:
    m = T.mappings.c
    return {r.source_column: (r.object_type_id or table.object_type_id, r.property_name or property_name(r.source_column))
            for r in conn.execute(sa.select(m.source_column, m.object_type_id, m.property_name).where(m.dataset_id == table.id))}


class _Reader:
    """Reads tables, and gives every record it met a number, which is what the rows carry."""

    def __init__(self, conn: Connection, ws: str, again: Mapping[str, Tables] | None = None, most: int = 0):
        """``again`` holds combined tables, by their file, that are made afresh when they are read, as a draft has them."""
        self.conn, self.ws, self.again, self.most = conn, ws, again or {}, most
        self.records: list[str] = []
        self.file_ids: set[str] = set()
        self._made: dict[str, Combined] = {}

    def keys(self) -> dict[str, str]:
        """The property that tells the objects of each type apart."""
        o = T.object_types.c
        return {i: key for i, key in self.conn.execute(sa.select(o.id, o.key_property).where(o.workspace_id == self.ws)) if key}

    def made(self, file: str) -> Combined:
        """One of ``again``. No table needs its own result, so this ends."""
        if file not in self._made:
            try:
                self._made[file] = _small_enough(combine(self, self.again[file], self.most), self.most)
            except CombineError as exc:
                raise CombineError(f"{file[:-4]}: {exc}") from exc
        return self._made[file]

    def read(self, ref: Ref) -> Loaded:
        if ref.file in self.again:
            c = self.made(ref.file)  # copied, because a step changes the rows it gets
            return Loaded([*c.out.columns], [dict(r) for r in c.out.rows], dict(c.kinds), {n: replace(c.origins[n]) for n in c.out.columns}, c.conditions)
        t = find(self.conn, self.ws, ref)
        if len(self.records) + t.row_count > MAX_ROWS_READ:
            raise CombineError(f"The tables have more than {MAX_ROWS_READ:,} rows together")
        columns = [c["name"] for c in t.columns]
        r = T.records.c
        rows = []
        for rid, values in self.conn.execute(sa.select(r.id, r.normalized).where(r.dataset_id == t.id).order_by(r.row_number)
                                             .execution_options(yield_per=1000)):
            row: dict[str, Any] = {c: _cell(values.get(c)) for c in columns}
            row[FROM] = (len(self.records),)
            self.records.append(rid)
            rows.append(row)
        self.file_ids.add(t.file_id)
        props = _properties(self.conn, t)
        m = T.made_files.c
        made = self.conn.execute(sa.select(m.columns, m.conditions).where(m.file_id == t.file_id)).first()
        # What was behind a column of a combined table counts as well: not every column of it is a property.
        behind = {c: frozenset((a, b) for a, b in x["reads"]) for c, x in made.columns.items()} if made else {}
        origins = {c: Origin(behind.get(c, frozenset()) | ({props[c]} if c in props else frozenset()), props.get(c)) for c in columns}
        return Loaded(columns, rows, {c: C.Kind.model_validate({"kind": _KINDS.get((t.profile.get(c) or {}).get("type"), TEXT)})
                                      for c in columns}, origins, frozenset((a, b) for a, b in made.conditions) if made else frozenset())


# --------------------------------------------------------------------------- the steps
@dataclass
class Combined:
    out: C.Cleaned
    kinds: dict[str, C.Kind]
    origins: dict[str, Origin]
    conditions: frozenset[Pair] = frozenset()  # what decided which rows there are
    used: frozenset[Pair] = frozenset()  # conditions, and what rows were matched by
    before: int = 0


def _key(cells: list[str], numbers: list[bool]) -> tuple | None:
    """What makes rows belong together: capitals and spaces do not matter, as for keys everywhere. None if one is empty."""
    out: list[Any] = []
    for cell, number in zip(cells, numbers):
        n = P.parse_number(cell) if number else None
        k = n if n is not None else P.normalize_key(cell)
        if k is None:
            return None
        out.append(k)
    return tuple(out)


def _reads(c: Combined, *columns: str) -> frozenset[Pair]:
    return frozenset().union(*(c.origins[x].reads for x in columns))


def _condition(c: Combined, pairs: frozenset[Pair]) -> None:
    c.conditions |= pairs
    c.used |= pairs


class _Near:
    """The rows of the other table whose name is written nearly like this one, and whose other columns are the same."""

    def __init__(self, s: Join, other: Loaded, numbers: list[bool]):
        self.on, self.numbers = s.on, numbers
        self.place = next(i for i, p in enumerate(s.on) if p.nearly)
        self.rows: dict[tuple, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
        for r in other.rows:
            if (k := self._rest([r[p.right] for p in s.on])) is not None and not P.is_null(name := r[s.on[self.place].right]):
                self.rows[k][name].append(r)
        self.names: dict[tuple, Names] = {}
        self.found: dict[tuple, tuple[list[str], bool]] = {}
        self.pairs: dict[tuple[str, str], None] = {}  # what was taken for the same, for the preview
        self.rows_near = self.rows_open = 0

    def _rest(self, cells: list[str]) -> tuple | None:
        i = self.place
        return _key(cells[:i] + cells[i + 1:], self.numbers[:i] + self.numbers[i + 1:])

    def find(self, r: dict) -> list[dict]:
        cells = [r[p.left] for p in self.on]
        name, rest = cells[self.place], self._rest(cells)
        if rest is None or P.is_null(name) or rest not in self.rows:
            return []
        if (found := self.found.get((rest, name))) is None:
            if len(self.found) >= MAX_NEAR:
                raise C.CleaningError(f"More than {MAX_NEAR:,} different names have no name that is quite the same. Keep fewer rows first")
            if rest not in self.names:
                self.names[rest] = Names(self.rows[rest])
            found = self.found[rest, name] = self.names[rest].find(name)
        names, unsure = found
        self.rows_open += unsure
        self.rows_near += bool(names)
        self.pairs.update(dict.fromkeys((name, n) for n in names))
        return [x for n in names for x in self.rows[rest][n]]


def _join(c: Combined, s: Join, other: Loaded, most: int) -> None:
    C._has(c.out, *(p.left for p in s.on))
    for x in (*(p.right for p in s.on), *s.take):
        if x not in other.columns:
            raise C.CleaningError(f"{s.table.file} has no column {x!r}")
    for p in s.on:
        if p.nearly and not c.kinds[p.left].kind == TEXT == other.kinds[p.right].kind:
            raise C.CleaningError(f"{p.left} and {p.right} have to be names to be nearly the same")
    names = {x: s.prefix + x for x in dict.fromkeys(s.take)}
    if s.how:
        C._free(c.out, s.how)
        if s.how.casefold() in {n.casefold() for n in names.values()}:
            raise C.CleaningError(f"There is already a column {s.how}")
    for n in names.values():
        try:
            C._free(c.out, n)
        except C.CleaningError as exc:
            raise C.CleaningError(f"{exc}. Put a word in front of the columns that come in") from exc
        if len(n) > 120:
            raise C.CleaningError("The name of a column that comes in would be too long")
    numbers = [c.kinds[p.left].kind == NUMBER == other.kinds[p.right].kind for p in s.on]
    at: dict[tuple, list[dict]] = defaultdict(list)
    for r in other.rows:
        if (k := _key([r[p.right] for p in s.on], numbers)) is not None:
            at[k].append(r)
    near = _Near(s, other, numbers) if any(p.nearly for p in s.on) else None
    rows: list[dict] = []
    matched = several = spread = 0
    for r in c.out.rows:
        k = _key([r[p.left] for p in s.on], numbers)
        found = at.get(k, []) if k is not None else []
        how = "same" if found else ""
        if near and not found:
            left_open = near.rows_open
            found = near.find(r)
            how = "nearly the same" if found else "several fit" if near.rows_open > left_open else ""
        if s.how:
            r = r | {s.how: how}
        matched += bool(found)
        several += len(found) > 1
        if s.keep == "unmatched":
            if not found:
                rows.append(r)
            continue
        if not found:
            if s.keep == "all":
                rows.append(r | dict.fromkeys(names.values(), ""))
            continue
        # Counted before it is written down: many rows that each meet many rows would fill the memory.
        spread += sum(len(f[FROM]) for f in found) + len(r[FROM]) * (len(found) if s.take else 1)
        if spread > MAX_SPREAD:
            raise C.CleaningError("Too many rows meet too many others. Join on more columns, or total one of the tables first")
        if not s.take:  # only asks whether there is a match, so it cannot repeat a row
            rows.append(r | {FROM: (*r[FROM], *(o for f in found for o in f[FROM]))})
            continue
        if s.several or len(found) == 1:
            if len(rows) + len(found) > most:
                raise C.CleaningError(f"The join gives more than {most:,} rows")
            rows += [r | {n: f[x] for x, n in names.items()} | {FROM: (*r[FROM], *f[FROM])} for f in found]
    if several and s.take and not s.several:
        raise C.CleaningError(f"{several:,} {'row meets' if several == 1 else 'rows meet'} several rows of {s.table.file}, so amounts "
                              "would be counted more than once. Join on more columns, or allow several matches")
    by = _reads(c, *(p.left for p in s.on)) | other.conditions | frozenset().union(*(other.origins[p.right].reads for p in s.on))
    c.used |= by
    if s.keep != "all" or s.several:
        _condition(c, by)
    total = len(c.out.rows)
    c.out.rows = rows
    for x, n in names.items():
        c.out.columns.append(n)
        c.kinds[n] = other.kinds[x]
        c.origins[n] = Origin(other.origins[x].reads | by, other.origins[x].same)
    if s.how:
        c.out.columns.append(s.how)
        c.kinds[s.how], c.origins[s.how] = C.Kind(), Origin(by)
    c.out.notes.append({"changed": 0, "left_out": 0 if s.keep == "all" else (matched if s.keep == "unmatched" else total - matched), "unread": 0,
                        "matched": matched, "unmatched": total - matched, "several": several,
                        **({"near": near.rows_near, "open": near.rows_open, "pairs": [list(p) for p in near.pairs][:MAX_PAIRS]} if near else {})})


def _append(c: Combined, other: Loaded, most: int) -> None:
    mine = {x.casefold(): x for x in c.out.columns}
    names = {x: mine.get(x.casefold(), x) for x in other.columns}
    for x, n in names.items():
        if n in c.out.columns:
            if c.kinds[n].kind != other.kinds[x].kind:
                c.kinds[n] = C.Kind()
            a, b = c.origins[n], other.origins[x]
            c.origins[n] = Origin(a.reads | b.reads, a.same if a.same == b.same else None)
        else:
            c.out.columns.append(n)
            c.kinds[n], c.origins[n] = other.kinds[x], other.origins[x]
    if len(c.out.rows) + len(other.rows) > most:
        raise C.CleaningError(f"There are more than {most:,} rows")
    blank = dict.fromkeys(c.out.columns, "")
    _condition(c, other.conditions)
    c.out.rows = [blank | r for r in c.out.rows] + [blank | {names.get(x, x): v for x, v in r.items()} for r in other.rows]
    c.out.notes.append({"changed": 0, "left_out": 0, "unread": 0, "added": len(other.rows)})


def _group(c: Combined, s: Group) -> None:
    C._has(c.out, *s.by, *(t.of for t in s.totals if t.of))
    if len({x.casefold() for x in (*s.by, *(t.column for t in s.totals))}) < len(s.by) + len(s.totals):
        raise C.CleaningError("Two columns of the result have the same name")
    for t in s.totals:
        kind = c.kinds[t.of].kind if t.of else NUMBER
        if t.how in ("sum", "average") and kind != NUMBER:
            raise C.CleaningError(f"{t.of} does not hold numbers. Calculate a column with number([{t.of}]) first")
    numbers = [c.kinds[b].kind == NUMBER for b in s.by]
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in c.out.rows:
        groups[tuple(k[0] if (k := _key([r[b]], [n])) else None for b, n in zip(s.by, numbers))].append(r)
    unread = 0
    rows = []
    for members in groups.values():
        row: dict[str, Any] = {b: members[0][b] for b in s.by}
        for t in s.totals:
            filled: list[Any] = [r[t.of] for r in members if not P.is_null(r[t.of])] if t.of else members
            if t.how == "count":
                row[t.column] = str(len(filled))
            elif t.how == "different":
                row[t.column] = str(len({_key([x], [c.kinds[t.of].kind == NUMBER]) for x in filled}))
            else:
                read = [y for x in filled if (y := c.kinds[t.of].read(x)) is not None]
                unread += len(filled) - len(read)
                v: Any = None
                if read:
                    v = min(read) if t.how == "smallest" else max(read) if t.how == "largest" else sum(read)
                    if t.how == "average":
                        v = round(v / len(read), 6)
                row[t.column] = "" if v is None else say(v)
        row[FROM] = tuple(dict.fromkeys(o for r in members for o in r[FROM]))
        rows.append(row)
    by = _reads(c, *s.by)
    _condition(c, by)
    kinds, origins = c.kinds, c.origins
    c.kinds = {b: kinds[b] for b in s.by}
    c.origins = {b: origins[b] for b in s.by}
    for t in s.totals:
        same_kind = t.how in ("smallest", "largest")
        c.kinds[t.column] = kinds[t.of] if same_kind else C.Kind(kind=NUMBER)
        c.origins[t.column] = Origin((origins[t.of].reads if t.of else frozenset()) | by)
    c.out.notes.append({"changed": 0, "left_out": 0, "unread": unread, "groups": len(rows)})
    c.out.columns, c.out.rows = [*s.by, *(t.column for t in s.totals)], rows


def _clean(c: Combined, s: Any, own: C.Own) -> None:
    """A cleaning step, and what it means for where the columns come from."""
    formula = C._formula(s.formula, c.kinds, own=own)[0].inputs if s.op in ("keep", "calculate") else set()
    C._run(s, c.out, c.kinds, "", own)
    if s.op == "keep":
        _condition(c, _reads(c, *formula))
    elif s.op == "unique":
        _condition(c, _reads(c, *s.columns))
    elif s.op == "calculate":
        c.origins[s.column] = Origin(_reads(c, *formula))
    elif s.op in ("replace", "fill"):
        c.origins[s.column] = c.origins[s.column].changed()
    elif s.op == "rename":
        c.origins[s.to] = c.origins.pop(s.column)
    elif s.op == "drop":
        for x in s.columns:
            c.origins.pop(x, None)


def by_name(name: str) -> str:
    """How code writes a column: ``row.invoice_number`` for "Invoice number"."""
    return re.sub(r"\W+", "_", name.casefold()).strip("_")


class _Table:
    """The columns of one table for the code, by their name as it is or as code writes it."""

    def __init__(self, name: str, columns: list[str], kinds: dict[str, C.Kind]):
        self.name, self.kinds, self.unread = name, kinds, set[tuple[int, str]]()
        said: dict[str, list[str]] = defaultdict(list)
        for x in columns:
            said[by_name(x)].append(x)
        self.columns = {**{n: xs[0] for n, xs in said.items() if len(xs) == 1}, **{x: x for x in columns}}

    def read(self, row: SP.Row, name: str) -> Any:
        if (x := self.columns.get(name)) is None:
            raise SP.CodeError(f"{self.name} has no column {name!r}")
        cell = row.cells[x]
        out = self.kinds[x].read(cell)
        if out is None and not P.is_null(cell):
            self.unread.add((id(row), x))
        return out


def _code(c: Combined, s: InCode, others: list[Loaded], functions: dict[str, SP.Function], most: int, keys: dict[str, str]) -> None:
    """Run it. Of a column that it copies, it is known where that comes from. Every other one, and which rows there are,
    can depend on each column that the code names, so it counts as worked out from all of them. ``keys`` says which property
    tells the objects of a type apart."""
    from .code_functions import dated  # it builds on this module
    f = SP.read(s.code, functions)
    if not f.on_tables:
        raise SP.CodeError("A step works on whole tables. Write it as in def settle(invoices: rows, payments: rows) -> rows:")
    if name := next((n for n, _, _ in f.calls if dated(functions[n], functions)), None):
        raise SP.CodeError(f"{name} uses today(), which would make old rows out of date")
    if len(f.inputs) != len(others) + 1:
        raise SP.CodeError(f"{f.name} takes {len(f.inputs)} tables, and the step has {len(others) + 1}, with the rows of the step before as the first")
    first = Loaded(c.out.columns, c.out.rows, c.kinds, c.origins, c.conditions)
    loaded = [first, *others]
    tables = [_Table(n, t.columns, t.kinds) for (n, _, _), t in zip(f.inputs, loaded)]
    for name, line in f.columns:
        if not any(name in t.columns for t in tables):
            raise SP.CodeError(f"No table has a column {name!r}", line)
    names = [*(first.columns if f.copies else []), *(x for x in f.writes if not f.copies or x not in first.columns)]
    if len({n.casefold() for n in names}) < len(names):
        raise SP.CodeError("Two columns of the result have the same name")
    if (wrong := next((n for n in f.writes if n == FROM or not 0 < len(n) <= 120 or any(ch < " " for ch in n)), None)) is not None:
        raise SP.CodeError(f"{wrong[:120]!r} cannot be the name of a column")
    given = [[SP.Row(t, r) for r in x.rows] for t, x in zip(tables, loaded)]
    made = f.call_on_tables(given, T.now().date(), functions)
    if len(made) > most:
        raise SP.CodeError(f"It gives more than {most:,} rows")
    if sum(len(r.cells[FROM]) for m in made for r in m.made_from) > MAX_SPREAD:
        raise SP.CodeError("The rows it gives are made from too many others")
    kinds: dict[str, C.Kind] = {}
    rows: list[dict[str, Any]] = []
    for m in made:
        row: dict[str, Any] = dict.fromkeys(names, "")
        if m.copied:
            if m.made_from[0].table is not tables[0]:
                raise SP.CodeError(f"copy_row copies a row of {tables[0].name}, the first table. Use new_row for the others")
            row |= {x: m.made_from[0].cells[x] for x in first.columns}
        for x, v in m.values.items():
            row[x] = "" if v is None else say(v)
            if v is None or v == "":
                continue
            kind = C.Kind.model_validate({"kind": SP._kind(v)})
            if kinds.setdefault(x, kind) != kind:
                raise SP.CodeError(f"{x} holds a {kinds[x].kind} in one row and a {kind.kind} in another")
        row[FROM] = tuple(dict.fromkeys(o for r in m.made_from for o in r.cells[FROM]))
        rows.append(row)
    by = frozenset().union(*(t.origins[y].reads for t, k in zip(loaded, tables) for w in f.words if (y := k.columns.get(w)) is not None),
                           *(t.conditions for t in others))
    origins = {x: Origin(by) for x in names}
    for x in (first.columns if f.copies else []):
        if any(m.copied and x not in m.values for m in made) or x not in f.writes:  # some rows keep the cell as it was
            origins[x] = Origin(first.origins[x].reads | by, None if x in f.writes else first.origins[x].same)
        if x not in f.writes:
            kinds[x] = first.kinds[x]
        elif x not in kinds or kinds[x].kind == first.kinds[x].kind:
            kinds[x] = first.kinds[x]
        elif any(m.copied and x not in m.values for m in made):
            kinds[x] = C.Kind()  # some rows keep the cell as it was, which is of another kind
    passed = _PassedOn(made, rows, tables, loaded, keys, {x: o.same for x, o in origins.items() if x not in f.writes})
    for x in f.writes:
        origins[x] = Origin(origins[x].reads, passed.of(x))
    _condition(c, by)
    left = len({id(r.cells) for m in made for r in m.made_from if r.table is tables[0]})
    before = len(c.out.rows)
    c.kinds, c.origins = {x: kinds.get(x, C.Kind()) for x in names}, origins
    c.out.columns, c.out.rows = names, rows
    c.out.notes.append({"changed": 0, "left_out": 0, "unread": sum(len(t.unread) for t in tables), "made": len(rows), "unused": before - left, "columns": names})


class _PassedOn:
    """Which columns that the code writes still hold one property as it was, of the very objects that their rows are about."""

    def __init__(self, made: list[SP.NewRow], rows: list[dict[str, Any]], tables: list[_Table], loaded: list[Loaded],
                 keys: dict[str, str], copied: dict[str, Pair | None]):
        self.made, self.rows, self.tables, self.loaded, self.keys = made, rows, tables, loaded, keys
        self.known = {x: p for x, p in copied.items() if p and p[1] == keys.get(p[0])}  # the columns that hold a key
        for x in {x for m in made for x in m.values}:
            if found := next((p for k, t in zip(tables, loaded) if (p := self._pair(k, t, x)) and p[1] == keys.get(p[0]) and self._holds(k, t, x)), None):
                self.known[x] = found

    @staticmethod
    def _pair(k: _Table, t: Loaded, column: str) -> Pair | None:
        return t.origins[x].same if (x := k.columns.get(column)) is not None else None

    def _holds(self, k: _Table, t: Loaded, column: str, keys: list[tuple[str, str]] | None = None) -> bool:
        """Whether every value is that of a row its own row is made from. With ``keys``, pairs of a column of the result
        and one of the table, only of a row about the same object: an amount moved from I2 to I1 is a new claim about I1."""
        x = k.columns[column]
        for m, row in zip(self.made, self.rows):
            if column in m.values:
                v = m.values[column]
                if v is None:
                    continue
                source = [r for r in m.made_from if r.table is k and t.kinds[x].read(r.cells[x]) == v]
            elif m.copied and column in self.loaded[0].columns:
                source = [m.made_from[0]] if k is self.tables[0] else []
            else:
                continue
            if not any(all(t.kinds[y].read(row[z]) == t.kinds[y].read(r.cells[y]) for z, y in keys or []) for r in source):
                return False
        return True

    def of(self, column: str) -> Pair | None:
        if column in self.known:
            return self.known[column]
        for k, t in zip(self.tables, self.loaded):
            if (pair := self._pair(k, t, column)) is None:
                continue
            key = (pair[0], self.keys.get(pair[0]))
            told = [y for y in t.columns if t.origins[y].same == key]
            here = [z for z, p in self.known.items() if p == key]
            if told and here and self._holds(k, t, column, [(z, told[0]) for z in here]):
                return pair
        return None


def combine(read: _Reader, t: Tables, most: int) -> Combined:
    from .code_functions import own_for_rows, ready  # it builds on this module
    own = own_for_rows(read.conn, read.ws)
    first = read.read(t.table)
    c = Combined(C.Cleaned(first.columns, first.rows), first.kinds, first.origins, before=len(first.rows))
    _condition(c, first.conditions)
    for i, s in enumerate(t.steps, start=1):
        try:
            if isinstance(s, Join):
                _join(c, s, read.read(s.table), most)
            elif isinstance(s, Append):
                _append(c, read.read(s.table), most)
            elif isinstance(s, Group):
                _group(c, s)
            elif isinstance(s, InCode):
                _code(c, s, [read.read(t) for t in s.tables], ready(read.conn, read.ws), most, read.keys())
            else:
                _clean(c, s, own)
        except (C.CleaningError, FormulaError, CombineError, C.TooMuch, SP.CodeError) as exc:
            raise CombineError(f"Step {i}: {exc}") from exc
        c.out.notes[-1]["rows"] = len(c.out.rows)
    if not c.out.columns:
        raise CombineError("The steps leave no column")
    return c


# --------------------------------------------------------------------------- the file, and where its rows come from
@dataclass
class Made:
    """What is kept beside the file: which records each line came from, and which properties each column did."""
    lines: dict[int, tuple[int, ...]]  # the line a row starts on -> positions in records
    records: list[str]
    columns: dict[str, dict]  # column -> {"reads": [[type, property]], "same": [type, property] or None}
    conditions: list[Pair]
    used: list[Pair]
    hidden: list[str] = field(default_factory=list)  # the columns not everyone can see, as it was made

    def packed(self) -> bytes:
        return gzip.compress(json.dumps({"records": self.records, "lines": {str(k): v for k, v in self.lines.items()}},
                                        separators=(",", ":")).encode(), 6)


def _file(c: Combined, records: list[str]) -> tuple[bytes, Made]:
    names = c.out.columns
    # Sorted, so that the same rows always give the same file.
    rows: list[tuple[list[str], Any]] = sorted(([r.get(n, "") for n in names], r[FROM]) for r in c.out.rows)
    lines: dict[int, tuple[int, ...]] = {}
    line = 1 + sum(_breaks(n) for n in names) + 1
    for values, origin in rows:
        lines[line] = origin
        line += 1 + sum(_breaks(x) for x in values)
    used = sorted({o for v in lines.values() for o in v})
    place = {o: i for i, o in enumerate(used)}
    return as_written(names, [values for values, _ in rows]).encode(), Made(
        {k: tuple(place[o] for o in v) for k, v in lines.items()}, [records[o] for o in used],
        {n: {"reads": sorted(c.origins[n].reads), "same": c.origins[n].same} for n in names}, sorted(c.conditions), sorted(c.used))


def _breaks(cell: str) -> int:
    return cell.replace("\r\n", "\n").replace("\r", "\n").count("\n")


@contextmanager
def alone() -> Iterator[None]:
    """Making a table takes memory, so this server makes one at a time."""
    with _one_at_a_time:
        yield


def _small_enough(c: Combined, most: int) -> Combined:
    if len(c.out.rows) > most:
        raise CombineError(f"The result has more than {most:,} rows")
    return c


def _build(engine: Engine, settings: Settings, ws: str, t: Tables) -> tuple[Combined, bytes, Made]:
    with alone(), engine.connect() as conn:
        if conn.dialect.name == "postgresql":  # all tables as they were at one moment
            conn = conn.execution_options(isolation_level="REPEATABLE READ")
        with conn.begin():
            return _build_on(conn, settings, ws, t)


def _build_on(conn: Connection, settings: Settings, ws: str, t: Tables, again: Mapping[str, Tables] | None = None) -> tuple[Combined, bytes, Made]:
    read = _Reader(conn, ws, again, settings.max_rows_per_file)
    c = _small_enough(combine(read, t, settings.max_rows_per_file), settings.max_rows_per_file)
    body, made = _file(c, read.records)
    made.hidden = hidden_columns(made.columns, made.conditions, View.load(conn, ws))
    if len(body) > settings.max_file_bytes:
        raise CombineError(f"The result is larger than {settings.max_file_bytes // (1024 * 1024)} MB")
    return c, body, made


def obtain(engine: Engine, settings: Settings, src: Any, t: Tables) -> Any:
    """The file of this run, in the shape a pull has."""
    from .source_reading import Got
    ws, name = src["workspace_id"], src["name"]
    with engine.connect() as conn:
        _after_those_it_reads(conn, ws, t)
    c, body, made = _build(engine, settings, ws, t)
    with engine.connect() as conn:
        if any(View.load(conn, ws).hides(*p) for p in made.conditions) and _shares_type(conn, ws, name):
            raise CombineError(f"Some people may not see why these rows were chosen, so they cannot be mixed with other {name}. "
                               "Make the table again under another name")
    near, unsure = (sum(n.get(k, 0) for n in c.out.notes) for k in ("near", "open"))
    said = [c.out.said().replace("The cleaning steps", "The steps"),
            f"{near:,} {'row was' if near == 1 else 'rows were'} matched by nearly the same name" if near else "",
            f"{unsure:,} {'was' if unsure == 1 else 'were'} left open, because several names fit" if unsure else ""]
    return Got(body, "csv", ". ".join(x for x in said if x), made=made)


def _after_those_it_reads(conn: Connection, ws: str, t: Tables) -> None:
    """Several tables that build on each other can be due at once, as after a draft. Each waits for those it is made from."""
    s, r = T.data_sources.c, T.source_runs.c
    files = {x.file for x in t.reads()}
    for x in conn.execute(sa.select(s.name, s.config, s.next_run_at, sa.exists().where(r.source_id == s.id).label("ran")).where(s.workspace_id == ws)):
        if f"{x.name}.csv" in files and x.config["kind"] == "tables" and (not x.ran or (x.next_run_at and T.aware(x.next_run_at) <= T.now())):
            raise NotYet


def _shares_type(conn: Connection, ws: str, name: str) -> bool:
    """Rows without a key belong to the type the table is named after, which another file may feed too."""
    d, f = T.datasets.c, T.files.c
    return conn.execute(sa.select(d.id).join(T.files, f.id == d.file_id).where(
        d.object_type_id == type_id_for(ws, P.table_concept(name, whole=True)), f.deleted_at.is_(None), f.filename != f"{name}.csv")).first() is not None


def try_out(engine: Engine, settings: Settings, ws: str, t: Tables) -> dict:
    """What the steps give with the tables as they are now. Nothing is saved."""
    try:
        c, _, made = _build(engine, settings, ws, t)
    except NotYet:
        raise CombineError(LOADING) from None
    return _shown(c, made)


def tried(conn: Connection, settings: Settings, ws: str, t: Tables, again: Mapping[str, Tables]) -> dict:
    """The same on a connection that sees a draft, which makes the tables in ``again`` afresh."""
    try:
        with alone():
            c, _, made = _build_on(conn, settings, ws, t, again)
    except NotYet:
        raise CombineError(LOADING) from None
    return _shown(c, made)


def _shown(c: Combined, made: Made) -> dict:
    return {"before": c.before, "after": len(c.out.rows), "steps": c.out.notes,
            "columns": [{"name": n, "kind": c.kinds[n].kind} for n in c.out.columns], "hidden": made.hidden,
            "rows": [[r.get(n, "")[:200] for n in c.out.columns] for r in c.out.rows[:10]]}


# --------------------------------------------------------------------------- keeping it
def keep(conn: Connection, ws: str, source_id: str, file_id: str, made: Made) -> None:
    """Note where the rows and columns of this file come from."""
    m = T.made_files
    conn.execute(m.delete().where(m.c.file_id == file_id))
    conn.execute(m.insert().values(file_id=file_id, workspace_id=ws, source_id=source_id, origins=made.packed(), columns=made.columns,
                                   conditions=made.conditions, used=made.used, hidden=made.hidden, made_at=T.now()))


def same_as_before(conn: Connection, file_id: str, made: Made) -> bool:
    """Whether the file in use was worked out from the same properties and hides the same columns. If not, equal rows are
    loaded again too, because the graph keeps its own note of both."""
    m = T.made_files.c
    row = conn.execute(sa.select(m.columns, m.conditions, m.hidden).where(m.file_id == file_id)).first()
    return row is not None and json.dumps([row.columns, row.conditions, row.hidden], sort_keys=True) == json.dumps(
        [made.columns, made.conditions, made.hidden], sort_keys=True)


def closed_to_cashflow(mapping: dict[str, str], hidden: Iterable[str]) -> str | None:
    """CashFlow shows its records to everyone in the workspace, so it gets no column that is hidden from some."""
    if used := sorted(set(mapping.values()) & set(hidden)):
        return f"{used[0]} is hidden from some people, and CashFlow shows it to everyone"
    return None


def was_made(conn: Connection, file_id: str) -> bool:
    """Whether this file is a combined table."""
    return conn.execute(sa.select(T.made_files.c.file_id).where(T.made_files.c.file_id == file_id)).first() is not None


def not_for_keys(conn: Connection, ws: str, file_id: str) -> set[str] | None:
    """The columns of a combined table that some people may not see. A key and a link show their value to everyone.
    None for a file that is no combined table."""
    m = T.made_files.c
    row = conn.execute(sa.select(m.columns, m.conditions).where(m.file_id == file_id)).first()
    return set(hidden_columns(row.columns, row.conditions, View.load(conn, ws))) if row else None


def plan_made(t: Any, profiles: dict[str, dict], concepts: set[str], repeats: set[str], plain: set[str],
              kept: dict[str, set[str]] | None = None) -> TablePlan:
    """Rows that carry the key of a type that exists say more about its objects. Other rows are something new, so Region
    totals and Month totals do not end up in one type Total."""
    known = P.table_concept(t.name) in concepts
    plan = plan_table(t.name, t.columns, profiles, concepts, rows=t.rows, repeats=repeats, plain=plain, whole=not known, kept=kept)
    if known and plan.key_column is None:
        plan = plan_table(t.name, t.columns, profiles, concepts, rows=t.rows, repeats=repeats, plain=plain, whole=True, kept=kept)
    if plan.key_column is None and plan.title_column is None:
        plan.title_column = next((m.column for m in plan.mappings if m.kind == "property" and m.column not in plain
                                  and profiles[m.column]["type"] == "text"), None)
    return plan


def settle(conn: Connection, ws: str, file_id: str, plans: list[TablePlan]) -> None:
    """Before a combined table goes into the graph: a value that is only passed on is no second source for itself, and a
    property worked out from others is hidden wherever one of those is."""
    m, o = T.made_files.c, T.object_types.c
    row = conn.execute(sa.select(m.columns, m.conditions, m.source_id).where(m.file_id == file_id)).first()
    if row is None:
        return
    # Only for the version in use is it kept which rows each row was made from.
    conn.execute(T.made_files.update().where(m.source_id == row.source_id, m.file_id != file_id).values(origins=None))
    if len(plans) != 1:
        return
    plan = plans[0]
    own = type_id_for(ws, plan.concept)
    types = {t.id: t for t in conn.execute(sa.select(o.id, o.key_property, o.title_property, o.properties).where(
        o.id.in_({type_id_for(ws, x.concept) for x in plan.mappings})))}
    pairs: set[tuple[str, str, str, str]] = set()
    view = View.load(conn, ws)
    hidden, closed = set(hidden_columns(row.columns, row.conditions, view)), any(view.hides(*p) for p in row.conditions)

    def names_its_own(key: str | None) -> bool:
        """Whether a row is about the object whose row it was made from. A key that was worked out can name another one."""
        t = types.get(own)
        return bool(t and key in row.columns and tuple(row.columns[key]["same"] or ()) == (own, t.key_property))

    for x in plan.mappings:
        if x.column not in row.columns:
            continue
        tid, t = type_id_for(ws, x.concept), types.get(type_id_for(ws, x.concept))
        prop = current_names(t.properties).get(x.property_name, x.property_name) if t else x.property_name
        origin = row.columns[x.column]
        if x.kind in ("property", "linked_property") and origin["same"] and tuple(origin["same"]) == (tid, prop) and not closed and (
                x.kind != "property" or names_its_own(plan.key_column)):
            x.kind, x.transform = "ignored", "none"
            x.rationale = f"'{x.column}' is passed on from the table it comes from, so it is not a second source for it"
            continue
        if x.kind in ("key", "link") or (x.column not in hidden and t and prop == t.key_property):
            continue
        reads = [*origin["reads"], *(row.conditions if tid == own else [])]
        pairs |= {(tid, name, rt, rp) for rt, rp in reads for name in {prop, x.property_name} if (rt, rp) != (tid, name)}
    if plan.title_column and all(x.kind == "ignored" for x in plan.mappings if x.column == plan.title_column):
        plan.title_column = None
    d = T.derived_properties
    have = {tuple(r) for r in conn.execute(sa.select(d.c.object_type_id, d.c.property, d.c.from_type_id, d.c.from_property).where(
        d.c.workspace_id == ws, d.c.object_type_id.in_({p[0] for p in pairs})))} if pairs else set()
    if new := sorted(pairs - have):
        # Never taken away: the history of an object still holds what was worked out before.
        conn.execute(d.insert(), [{"workspace_id": ws, "object_type_id": a, "property": b, "from_type_id": e, "from_property": g}
                                  for a, b, e, g in new])


def origins_of(conn: Connection, ws: str, record_id: str, view: View, most: int = 100) -> dict | None:
    """The rows this row was made from. None if there is no such row, and no ``by`` if it was not made here."""
    r, f, m = T.records.c, T.files.c, T.made_files.c
    rec = conn.execute(sa.select(r.file_id, r.location).where(r.id == record_id, r.workspace_id == ws)).first()
    if rec is None:
        return None
    made = conn.execute(sa.select(T.made_files, T.data_sources.c.name).select_from(T.made_files.outerjoin(
        T.data_sources, T.data_sources.c.id == m.source_id)).where(m.file_id == rec.file_id)).first()
    if made is None:
        return {"by": None, "items": [], "total": 0}
    if any(view.hides(t, p) for t, p in made.used):
        raise PermissionError  # which rows belong together says something about the hidden property
    ids: list[str] = []
    if made.origins:
        kept = json.loads(gzip.decompress(made.origins))
        ids = [kept["records"][i] for i in kept["lines"].get(str((rec.location or {}).get("line")), [])]
    shown = ids[:most]
    rows = {x.id: x for x in conn.execute(sa.select(
        r.id, r.row_number, r.dataset_id, r.data, r.object_id, r.location, f.filename, m.file_id.label("made")).select_from(
        T.records.join(T.files, f.id == r.file_id).outerjoin(T.made_files, m.file_id == r.file_id)).where(
        r.id.in_(shown), r.workspace_id == ws, f.deleted_at.is_(None)))}
    items = [{"record_id": x.id, "file": x.filename, "row_number": x.row_number, "location": x.location, "dataset_id": x.dataset_id,
              "object_id": x.object_id, "data": view.row(x.dataset_id, x.data), "combined": x.made is not None}
             for i in shown if (x := rows.get(i))]
    return {"by": made.name or "a combined table that was deleted", "items": items, "total": len(ids),
            "gone": len(shown) - len(items) if ids else None}


# --------------------------------------------------------------------------- definitions
def choices(conn: Connection, ws: str) -> list[dict]:
    """The tables an owner can combine."""
    f, d = T.files.c, T.datasets.c
    rows = conn.execute(sa.select(f.filename, d.source_part, d.name, d.columns, d.row_count).join(T.datasets, d.file_id == f.id).where(
        f.workspace_id == ws, f.deleted_at.is_(None), f.duplicate_of.is_(None), f.status.in_(_READ), d.kind == "table")
        .order_by(f.filename, f.created_at.desc(), d.created_at)).all()
    out: dict[tuple[str, str], dict] = {}
    for r in rows:
        out.setdefault((r.filename, r.source_part or ""), {
            "file": r.filename, "part": r.source_part or "", "name": r.name, "rows": r.row_count,
            "columns": [{"name": c["name"], "kind": _KINDS.get(c.get("type") or "", TEXT)} for c in r.columns]})
    return list(out.values())


def check(conn: Connection, ws: str, name: str, t: Tables, source_id: str | None = None) -> None:
    """Refuse a result that would replace something else, or that needs itself."""
    s, f, m = T.data_sources.c, T.files.c, T.made_files.c
    own = f"{name}.csv"
    needs = {f"{r.name}.csv".casefold(): {x["file"].casefold() for x in _refs(r.config)} for r in conn.execute(
        sa.select(s.id, s.name, s.config).where(s.workspace_id == ws)) if r.config["kind"] == "tables" and r.id != source_id}
    todo, seen = [r.file.casefold() for r in t.reads()], set[str]()
    while todo:
        x = todo.pop()
        if x == own.casefold():
            raise CombineError(f"{name} would need its own result")
        if x not in seen:
            seen.add(x)
            todo += needs.get(x, ())
    if source_id is None and conn.execute(sa.select(f.id).where(
            f.workspace_id == ws, sa.func.lower(f.filename) == own.lower(), f.deleted_at.is_(None),
            f.id.not_in(sa.select(m.file_id).where(m.workspace_id == ws)))).first():
        raise CombineError(f"There is already a file called {own}. Choose another name")


def _refs(config: dict) -> list[dict]:
    return [config["table"], *(s["table"] for s in config["steps"] if "table" in s), *(t for s in config["steps"] for t in s.get("tables", ()))]


def read_by(conn: Connection, ws: str, filename: str) -> list[str]:
    """The names of the combined tables that read this file, themselves or through another one."""
    s = T.data_sources.c
    needs = {r.name: {x["file"] for x in _refs(r.config)} for r in conn.execute(
        sa.select(s.name, s.config).where(s.workspace_id == ws)) if r.config["kind"] == "tables"}
    out, todo = set[str](), [filename]
    while todo:
        x = todo.pop()
        new = {n for n, files in needs.items() if x in files} - out
        out |= new
        todo += [f"{n}.csv" for n in new]
    return sorted(out)


def _withdraw(conn: Connection, ws: str) -> None:
    """CashFlow shows its records to everyone, so those it took from a column that is hidden now are taken out at once.
    They come back with the next run once everyone may see the column again."""
    from . import cashflow_feed as F
    f, m, fl = T.cashflow_feeds.c, T.made_files.c, T.files.c
    feeds = conn.execute(sa.select(f.source_id, f.mapping, T.data_sources.c.name).join(
        T.data_sources, T.data_sources.c.id == f.source_id).where(f.workspace_id == ws, f.source_id.in_(sa.select(m.source_id)))).all()
    if not feeds:
        return
    F.C.lock(conn, ws)  # a run that is writing its records finishes first, and one that starts sees what is hidden
    view = View.load(conn, ws)
    for feed in feeds:
        made = conn.execute(sa.select(m.columns, m.conditions).join(T.files, fl.id == m.file_id).where(
            m.source_id == feed.source_id, fl.deleted_at.is_(None), fl.status.notin_(["SUPERSEDED", "FAILED", "CANCELLED"]))).all()
        if any(closed_to_cashflow(feed.mapping, hidden_columns(x.columns, x.conditions, view)) for x in made):
            F.replace(conn, ws, feed.source_id, f"{feed.name}.csv", [])


def changed(conn: Connection, ws: str, filename: str | None = None) -> int:
    """A file was loaded or deleted: make again what follows it. With no name, who sees what changed, and that concerns all,
    because a hidden value may be the key of a row."""
    s = T.data_sources
    due = [r.id for r in conn.execute(sa.select(s.c.id, s.c.config, s.c.every).where(s.c.workspace_id == ws))
           if r.config["kind"] == "tables" and (filename is None or (
               r.every == "change" and filename in {x["file"] for x in _refs(r.config)}))]
    if filename is None:
        _withdraw(conn, ws)
    if due:
        conn.execute(s.update().where(s.c.id.in_(due)).values(next_run_at=T.now()))
    return len(due)
