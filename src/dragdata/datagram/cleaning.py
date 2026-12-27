"""Cleaning steps: what an owner wants done to the rows of a source before they are loaded.

Steps run in order. A condition or a new value is a formula, read by the same small parser as calculated properties, over
the columns as they are at that step. It can call the functions in code of the workspace, which come in as ``own``.

* **The same row always gives the same result.** What a column holds (numbers, dates and in which order) is settled when
  the steps are saved and kept with them. So a pull of ten changed rows cleans them exactly like a pull of everything.
* **Nothing disappears unseen.** Each step says how many rows it changed or left out, and how many cells it could not read.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from decimal import DecimalException
from typing import Annotated, Any, Literal

from pydantic import Field

from . import profiling as P
from .actions import _number, _Strict
from .formulas import DATE, FUNCTIONS, NUMBER, TEXT, YESNO, Expr, FormulaError, _Parser, _simple, say, tokens
from .small_python import TooMuch

MAX_STEPS = 20
Column = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]+$")]
Formula = Annotated[str, Field(min_length=1, max_length=1000)]


class CleaningError(ValueError):
    pass


class Keep(_Strict):
    """Rows for which the formula is yes. A row for which it cannot be known is left out, and counted apart."""
    op: Literal["keep"]
    formula: Formula


class Calculate(_Strict):
    """A new column, or new values for one that is there."""
    op: Literal["calculate"]
    column: Column
    formula: Formula


class Tidy(_Strict):
    """No spaces at the ends, and one space where there were several."""
    op: Literal["tidy"]
    columns: list[Column] = Field(default_factory=list, max_length=500)  # empty: all


class Replace(_Strict):
    """Whole values, such as "Bombay" by "Mumbai". Capitals and spaces at the ends do not matter."""
    op: Literal["replace"]
    column: Column
    changes: dict[Annotated[str, Field(max_length=500)], Annotated[str, Field(max_length=500)]] = Field(min_length=1, max_length=500)


class Fill(_Strict):
    op: Literal["fill"]
    column: Column
    value: str = Field(min_length=1, max_length=500)


class Rename(_Strict):
    op: Literal["rename"]
    column: Column
    to: Column


class Drop(_Strict):
    op: Literal["drop"]
    columns: list[Column] = Field(min_length=1, max_length=500)


class Unique(_Strict):
    """The first row for each combination of these columns."""
    op: Literal["unique"]
    columns: list[Column] = Field(min_length=1, max_length=20)


Step = Annotated[Keep | Calculate | Tidy | Replace | Fill | Rename | Drop | Unique, Field(discriminator="op")]


class Kind(_Strict):
    """How the cells of a column are read."""
    kind: Literal["number", "date", "yes or no", "text"] = "text"
    mark: Literal["percent", "dr_cr"] | None = None
    month_first: bool = False

    def read(self, cell: str) -> Any:
        """The value of a cell, or None when it is empty or of another kind."""
        if P.is_null(cell):
            return None
        if self.kind == NUMBER:
            return P.read_number(cell, self.mark)
        if self.kind == DATE:
            found = P.parse_date(cell, self.month_first)
            return date.fromisoformat(found[:10]) if found else None
        if self.kind == YESNO:
            return P._BOOL.get(cell.strip().lower())
        return cell


Row = dict[str, str]
Own = dict[str, tuple[Callable, str, str]]  # from code_functions.own_for_rows


def kinds_of(columns: list[str], rows: list[Row]) -> dict[str, Kind]:
    """What each column holds, judged from these rows."""
    out = {}
    for c in columns:
        values = [r.get(c) or "" for r in rows]
        mark = P.marked_as(values)
        kind = {"integer": NUMBER, "decimal": NUMBER, "date": DATE, "datetime": DATE, "boolean": YESNO}.get(P.infer_kind(values, mark), TEXT)
        out[c] = Kind(kind=kind, mark=mark if kind == NUMBER else None,
                      month_first=kind == DATE and P.day_month_order(values) == "month")
    return out


@dataclass
class Cleaned:
    columns: list[str]
    rows: list[Row]
    notes: list[dict] = field(default_factory=list)  # one for each step: {"text", "rows"}

    def said(self) -> str:
        """What a pull says about it: only the steps that left rows out or could not read a cell."""
        out = sum(n["left_out"] for n in self.notes)
        unread = sum(n["unread"] for n in self.notes)
        parts = ([f"The cleaning steps left out {out:,} {'row' if out == 1 else 'rows'}"] if out else []) \
            + ([f"{unread:,} {'cell' if unread == 1 else 'cells'} could not be read by a formula"] if unread else [])
        return ". ".join(parts)


def clean(columns: list[str], rows: list[Row], steps: list[Step], kinds: dict[str, Kind], key: str = "", own: Own | None = None) -> Cleaned:
    """Run every step. ``key`` is the column that tells rows apart when only changes are read, so no step may touch it."""
    out = Cleaned(list(columns), [dict(r) for r in rows])
    known = {c: kinds.get(c, Kind()) for c in columns}
    for i, step in enumerate(steps, start=1):
        try:
            _run(step, out, known, key, own)
        except (CleaningError, FormulaError, TooMuch) as exc:
            raise CleaningError(f"Step {i}: {exc}") from exc
    if not out.columns:
        raise CleaningError("The steps leave no column")
    return out


def _has(out: Cleaned, *columns: str) -> None:
    for c in columns:
        if c not in out.columns:
            raise CleaningError(f"There is no column {c!r} at this point")


def _free(out: Cleaned, column: str, besides: str = "") -> None:
    if other := next((c for c in out.columns if c.casefold() == column.casefold() and c != besides), None):
        raise CleaningError(f"There is already a column {other!r}")


def _run(step: Any, out: Cleaned, known: dict[str, Kind], key: str, own: Own | None = None) -> None:
    touched = {"calculate": lambda: [step.column], "replace": lambda: [step.column], "fill": lambda: [step.column],
               "rename": lambda: [step.column], "drop": lambda: step.columns, "tidy": lambda: step.columns}.get(step.op, list)()
    if key and key in touched:
        raise CleaningError(f"{key} tells the rows apart, so it has to stay as it is")
    if key and step.op == "unique":
        raise CleaningError("Rows cannot be compared with each other when only changes are read")
    changed = left_out = unread = 0
    if step.op == "keep":
        test, problem = _formula(step.formula, known, YESNO, own)
        kept = []
        for r in out.rows:
            v = test(r)
            unread += problem(r)
            if v:
                kept.append(r)
        left_out, out.rows = len(out.rows) - len(kept), kept
    elif step.op == "calculate":
        if step.column not in out.columns:
            _free(out, step.column)
        value, problem = _formula(step.formula, known, own=own)
        for r in out.rows:
            new = "" if (v := value(r)) is None else say(v)
            unread += problem(r)
            changed += new != r.get(step.column, "")
            r[step.column] = new
        if step.column not in out.columns:
            out.columns.append(step.column)
        known[step.column] = Kind(kind=value.kind)
    elif step.op == "tidy":
        _has(out, *step.columns)
        columns = [c for c in step.columns or out.columns if c != key]
        for r in out.rows:
            before = [r.get(c, "") for c in columns]
            after = [re.sub(r"\s+", " ", v).strip() for v in before]
            if after != before:
                changed += 1
                r.update(zip(columns, after))
    elif step.op == "replace":
        _has(out, step.column)
        to = {k.strip().casefold(): v for k, v in step.changes.items()}
        for r in out.rows:
            other = to.get(r.get(step.column, "").strip().casefold())
            if other is not None and other != r.get(step.column):
                r[step.column], changed = other, changed + 1
    elif step.op == "fill":
        _has(out, step.column)
        for r in out.rows:
            if P.is_null(r.get(step.column)):
                r[step.column], changed = step.value, changed + 1
    elif step.op == "rename":
        _has(out, step.column)
        _free(out, step.to, besides=step.column)
        out.columns = [step.to if c == step.column else c for c in out.columns]
        known[step.to] = known.pop(step.column)
        for r in out.rows:
            r[step.to] = r.pop(step.column, "")
    elif step.op == "drop":
        _has(out, *step.columns)
        out.columns = [c for c in out.columns if c not in step.columns]
        for c in step.columns:
            known.pop(c, None)
            for r in out.rows:
                r.pop(c, None)
    elif step.op == "unique":
        _has(out, *step.columns)
        seen, kept = set(), []
        for r in out.rows:
            k = tuple(r.get(c, "").strip().casefold() for c in step.columns)
            if k not in seen:
                seen.add(k)
                kept.append(r)
        left_out, out.rows = len(out.rows) - len(kept), kept
    out.notes.append({"changed": changed, "left_out": left_out, "unread": unread})


class _Value:
    """A formula over a row of text cells."""

    def __init__(self, expr: Expr, known: dict[str, Kind], inputs: set[str]):
        self.expr, self.kind, self.known, self.inputs = expr, expr.kind, dict(known), inputs

    def __call__(self, row: Row) -> Any:
        try:
            return self.expr.run((lambda name: self.known[name].read(row.get(name, "")), date.min))
        except (DecimalException, OverflowError):
            return None


def _formula(text: str, known: dict[str, Kind], kind: str = "", own: Own | None = None) -> tuple[_Value, Callable[[Row], int]]:
    """The formula, and how many cells it uses that hold something it cannot read. Ask that after working out the row."""
    found = [*tokens(text), ("end", "")]
    if any(k == "name" and v.lower() == "today" and after == ("op", "(") for (k, v), after in zip(found, found[1:])):
        raise FormulaError("today() would make old rows out of date. Use it in a formula of the object type instead")
    failed: list[None] = []

    def number(cell: str) -> Any:
        found = _number(cell)
        if found is None and not P.is_null(cell):
            failed.append(None)
        return found
    p = _Parser(text, {c: k.kind for c, k in known.items()})
    p.functions = {**FUNCTIONS, **(own or {}), "number": (_simple("number", NUMBER, number, TEXT), *FUNCTIONS["number"][1:])}
    expr = p.whole()
    if kind and expr.kind != kind:
        raise FormulaError(f"It must give {kind}, and gives a {expr.kind}")
    used = [(c, known[c]) for c in sorted(p.inputs) if known[c].kind != TEXT]

    def unread(row: Row) -> int:
        texts = len(failed)
        failed.clear()
        return texts + sum(1 for c, k in used if not P.is_null(row.get(c)) and k.read(row.get(c, "")) is None)
    return _Value(expr, known, set(p.inputs)), unread
