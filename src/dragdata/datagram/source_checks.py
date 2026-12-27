"""What must be true of the rows of a source, or of a combined table, before they replace the earlier ones.

A check that is broken either stops the pull, which is then held like any other pull that looks wrong, or only says so.
Stopping keeps the earlier data in use, and with it everything that is made from this table.

* **Judged on every row that would be loaded**, after the cleaning steps, also when only changed rows were read.
* **What a column holds is settled when the checks are saved**, as for cleaning steps. A column that turns from numbers
  into text therefore breaks its check instead of quietly passing it.
* **What cannot be known does not pass unseen.** An empty cell is a matter for "is filled in". A cell that cannot be read
  breaks the check that needs it.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import TYPE_CHECKING, Annotated, Any, Literal

import sqlalchemy as sa
from pydantic import Field, TypeAdapter, model_validator
from sqlalchemy.engine import Connection

from . import db as T
from . import profiling as P
from .actions import _Strict
from .cleaning import CleaningError, Column, Formula, Kind, Own, Row, TooMuch, _formula, kinds_of
from .formulas import DATE, NUMBER, TEXT, YESNO, FormulaError
from .source_reading import _text

if TYPE_CHECKING:
    from datetime import date

K = T.source_checks
MAX_CHECKS = 20
NAMED = 5  # rows that a result points at
ENOUGH = 20  # rows from which a check can be suggested
_NAMES_ONE = re.compile(r"(^|[^a-z])(id|no|number|code|key)$|[a-z](Id|ID|No|Number|Code|Key)$", re.ASCII)


class _Check(_Strict):
    then: Literal["stop", "warn"] = "stop"


class _OfRows(_Check):
    allow: float = Field(default=0, ge=0, lt=100)  # percent of the rows that may break it


class Filled(_OfRows):
    kind: Literal["filled"]
    column: Column


class Unique(_OfRows):
    """No two rows have the same values here. Rows with nothing in any of the columns are left to ``filled``."""
    kind: Literal["unique"]
    columns: list[Column] = Field(min_length=1, max_length=20)


class OneOf(_OfRows):
    """Capitals, and spaces at the ends, do not matter."""
    kind: Literal["one_of"]
    column: Column
    values: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=200)


class Rule(_OfRows):
    kind: Literal["rule"]
    formula: Formula


class Recent(_Check):
    """The newest date of a column, so that a source nobody updates any more is noticed."""
    kind: Literal["recent"]
    column: Column
    days: int = Field(ge=0, le=3650)


class Count(_Check):
    kind: Literal["count"]
    least: int | None = Field(default=None, ge=1, le=100_000_000)
    most: int | None = Field(default=None, ge=1, le=100_000_000)

    @model_validator(mode="after")
    def _some(self) -> Count:
        if self.least is None and self.most is None:
            raise ValueError("say how many rows there must be at least or at most")
        if self.least is not None and self.most is not None and self.least > self.most:
            raise ValueError("the least is more than the most")
        return self


Check = Annotated[Filled | Unique | OneOf | Rule | Recent | Count, Field(discriminator="kind")]
CHECKS = TypeAdapter(list[Check])
KINDS = TypeAdapter(dict[str, Kind])


class Checks(_Strict):
    checks: list[Check] = Field(default_factory=list, max_length=MAX_CHECKS)


class Broken(ValueError):
    """The check cannot be done with these rows."""


def cells(t: Any) -> tuple[list[str], list[Row], list[int]]:
    """An extracted table as text, and the number that each row has in its file."""
    at = [(where or {}).get("row", i) if isinstance(where, dict) else i for i, where in enumerate(t.locations or [None] * len(t.rows), start=1)]
    return t.columns, [{n: _text(r.get(n)) for n in t.columns} for r in t.rows], at


# --------------------------------------------------------------------------- doing them
def _breaks(c: Any, columns: list[str], rows: list[Row], kinds: dict[str, Kind], own: Own | None = None) -> tuple[list[int], str]:
    """The rows that break it, and what to say after how many they are."""
    for n in getattr(c, "columns", None) or ([c.column] if hasattr(c, "column") else []):
        if n not in columns:
            raise Broken(f"There is no column {n!r}")
    if c.kind == "filled":
        return [i for i, r in enumerate(rows) if P.is_null(r[c.column])], f"without {c.column}"
    if c.kind == "unique":
        seen: set[tuple[str, ...]] = set()
        out = []
        for i, r in enumerate(rows):
            mine = tuple("" if P.is_null(r[n]) else r[n].strip() for n in c.columns)
            if mine in seen:
                out.append(i)
            elif any(mine):
                seen.add(mine)
        return out, f"with the same {' and '.join(c.columns)} as an earlier row"
    if c.kind == "one_of":
        known = {v.strip().casefold() for v in c.values}
        few = ", ".join(c.values[:4]) + (f" or {len(c.values) - 4} more" if len(c.values) > 4 else "")
        return [i for i, r in enumerate(rows) if not P.is_null(r[c.column]) and r[c.column].strip().casefold() not in known], f"where {c.column} is not one of {few}"
    try:
        holds, unread = _formula(c.formula, {n: kinds.get(n, Kind()) for n in columns}, YESNO, own)
    except (FormulaError, CleaningError) as exc:
        raise Broken(str(exc)) from exc
    out = []
    for i, r in enumerate(rows):
        found = holds(r)
        if unread(r) or found is False:  # asked after working it out, and for every row
            out.append(i)
    return out, f"that break the rule {c.formula}"


def _newest(c: Recent, columns: list[str], rows: list[Row], kinds: dict[str, Kind], today: date) -> str | None:
    if c.column not in columns:
        raise Broken(f"There is no column {c.column!r}")
    kind = kinds.get(c.column, Kind())
    if kind.kind != DATE:
        raise Broken(f"{c.column} does not hold dates")
    found = max((d for r in rows if (d := kind.read(r[c.column])) is not None), default=None)
    if found is None:
        return f"No date in {c.column} can be read"
    ago = (today - found).days
    return f"The newest {c.column} is {ago:,} days ago, and at most {c.days:,} are expected" if ago > c.days else None


def run(checks: Iterable[Any], columns: list[str], rows: list[Row], at: list[int], kinds: dict[str, Kind], today: date | None = None,
        own: Own | None = None) -> list[dict]:
    """One result for each check: whether it holds, and what to tell when it does not. No value of a row is told."""
    out = []
    for c in checks:
        said, bad = None, []
        try:
            if c.kind == "count":
                n = len(rows)
                if c.least is not None and n < c.least:
                    said = f"There are {n:,} rows, and at least {c.least:,} are expected"
                elif c.most is not None and n > c.most:
                    said = f"There are {n:,} rows, and at most {c.most:,} are expected"
            elif c.kind == "recent":
                said = _newest(c, columns, rows, kinds, today or T.now().date())
            else:
                bad, what = _breaks(c, columns, rows, kinds, own)
                if len(bad) * 100 > c.allow * len(rows):
                    said = f"{len(bad):,} of {len(rows):,} {'row' if len(rows) == 1 else 'rows'} {what}"
        except (Broken, TooMuch) as exc:
            said, bad = str(exc), []
        out.append({"ok": said is None, "then": c.then, "message": said or "", "broken": len(bad), "rows": [at[i] for i in bad[:NAMED]]})
    return out


def told(results: list[dict], then: str) -> str:
    """The broken checks of one sort in words."""
    return ". ".join(r["message"] for r in results if not r["ok"] and r["then"] == then)


def suggest(columns: list[str], rows: list[Row], kinds: dict[str, Kind]) -> list[dict]:
    """Checks that the rows there are now pass, and that a bad file would likely break. A person chooses among them."""
    if len(rows) < ENOUGH:
        return []
    keys: list[dict] = []
    limits: list[dict] = []
    lists: list[dict] = []
    for n in columns:
        held = [r[n].strip() for r in rows if not P.is_null(r[n])]
        plain = n if n.isidentifier() else f"[{n}]"
        if _NAMES_ONE.search(n) or _NAMES_ONE.search(n.lower()):  # never a list of these: a new customer is no mistake
            if len(held) == len(rows):
                keys += [{"kind": "filled", "column": n}, *([{"kind": "unique", "columns": [n]}] if len(set(held)) == len(held) else [])]
        elif kinds[n].kind == NUMBER and held and "]" not in n and all((v := kinds[n].read(x)) is not None and v >= 0 for x in held):
            limits.append({"kind": "rule", "formula": f"{plain} >= 0"})
        elif kinds[n].kind == TEXT and held and len(few := sorted({v.casefold(): v for v in held}.values())) <= 8 and len(few) * 5 <= len(held) \
                and all(len(v) <= 40 for v in few):
            lists.append({"kind": "one_of", "column": n, "values": few})
    return [*keys[:6], *limits[:4], *lists[:4]]


# --------------------------------------------------------------------------- keeping them
def of(conn: Connection, source_id: str) -> Any:
    return conn.execute(sa.select(K).where(K.c.source_id == source_id)).first()


def look(body: Checks, t: Any, own: Own | None = None) -> tuple[list[dict], dict[str, Kind]]:
    """What these checks say of a table, and how its columns are read. A check that cannot be done is refused."""
    columns, rows, at = cells(t)
    kinds = kinds_of(columns, rows)
    for i, c in enumerate(body.checks, start=1):
        try:
            if c.kind == "recent":
                _newest(c, columns, [], kinds, T.now().date())
            elif c.kind != "count":
                _breaks(c, columns, [], kinds, own)
        except Broken as exc:
            raise CleaningError(f"Check {i}: {exc}") from exc
    return run(body.checks, columns, rows, at, kinds, own=own), kinds


def save(conn: Connection, ws: str, source_id: str, body: Checks, kinds: dict[str, Kind]) -> None:
    conn.execute(K.delete().where(K.c.source_id == source_id))
    if body.checks:
        conn.execute(K.insert().values(source_id=source_id, workspace_id=ws, version=T.new_id("chk"), checks=[c.model_dump(mode="json") for c in body.checks],
                                       kinds={n: k.model_dump(mode="json") for n, k in kinds.items()}, results=None, checked_at=None))


def of_pull(saved: Any, t: Any, own: Own | None = None) -> list[dict]:
    return run(CHECKS.validate_python(saved.checks), *cells(t), KINDS.validate_python(saved.kinds), own=own)


def remember(conn: Connection, saved: Any, results: list[dict]) -> set[int]:
    """Keep what the last pull gave, unless the checks were changed meanwhile. Returns those that are newly broken."""
    if not conn.execute(K.update().where(K.c.source_id == saved.source_id, K.c.version == saved.version).values(
            results=results, checked_at=T.now())).rowcount:
        return set()
    before = {i for i, r in enumerate(saved.results or []) if not r["ok"]}
    return {i for i, r in enumerate(results) if not r["ok"]} - before
