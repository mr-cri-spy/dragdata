"""Two files for the same month, such as a salary sheet and its correction under another name.

Rows of such a sheet have no key, as the next month brings the same employees again. So a corrected sheet adds to the one it was sent to
correct, and the month counts twice. Nobody can tell from the files alone whether the second is a correction or says something more, such
as arrears. So nothing is taken away here, and the finding says what to do.
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from .discovery import MONTHS, may_count
from .profiling import is_id_like, norm_name, tokens

D, F, R = T.datasets.c, T.files.c, T.records.c
MAX_ROWS = 20_000  # of each of the two. They are read one by one, and sheets for one month are short
_NUMBERS = ("integer", "decimal")


def _tells_whose(column: str, kind: str) -> bool:
    """Whether it says whose row it is or of which month. A number does so only as a code, a month or a year. The place of a row in the
    list does not, because a correction can move it."""
    return not may_count(column) and (kind not in _NUMBERS or is_id_like(column) or norm_name(column) in MONTHS or "year" in tokens(column)[-1:])


def _rows(conn: Connection, dataset_id: str, names: list[str]) -> dict[str, set[str]]:
    """The records by what these columns say."""
    out: dict[str, set[str]] = {}
    for said, oid in conn.execute(sa.select(R.normalized, R.object_id).where(R.dataset_id == dataset_id, R.object_id.is_not(None))):
        out.setdefault(json.dumps([str((said or {}).get(n) or "").casefold() for n in names]), set()).add(oid)
    return out


def other_numbers(conn: Connection, ws: str, dataset_id: str) -> int:
    """How many rows of this table another file has too, for the same month and with other numbers. Zero if it is not for months, or if the
    two have less than half of their rows in common, as the sheets of two branches have. Equal rows are counted once anyway."""
    mine = conn.execute(sa.select(T.datasets).join(T.files, F.id == D.file_id).where(
        D.id == dataset_id, F.deleted_at.is_(None), F.status != "SUPERSEDED")).first()
    if mine is None or not 0 < mine.row_count <= MAX_ROWS or not any(norm_name(c["name"]) in MONTHS for c in mine.columns):
        return 0
    kinds = {c["name"]: c["type"] for c in mine.columns}
    names = sorted(n for n, kind in kinds.items() if _tells_whose(n, kind))
    if all(norm_name(n) in MONTHS or "year" in tokens(n)[-1:] for n in names):  # the month alone does not say whose row it is
        return 0
    own: dict[str, set[str]] | None = None
    most = 0
    for other in conn.execute(sa.select(D.id, D.columns).join(T.files, F.id == D.file_id).where(
            D.workspace_id == ws, D.object_type_id == mine.object_type_id, D.id != dataset_id, D.file_id != mine.file_id, D.row_count.between(1, MAX_ROWS),
            F.deleted_at.is_(None), F.status != "SUPERSEDED")).all():
        if {c["name"] for c in other.columns} != kinds.keys():
            continue
        own = _rows(conn, dataset_id, names) if own is None else own
        theirs = _rows(conn, other.id, names)
        both = own.keys() & theirs.keys()
        if 2 * len(both) >= min(len(own), len(theirs)):
            most = max(most, sum(own[k] != theirs[k] for k in both))
    return most
