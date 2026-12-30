"""Conditions that the database looks at first, so that a metric over a large type does not read every record of it.

What a condition means is written down once, in ``conditions.compare``, and every record that is read is still checked
there. The database only leaves out records of which it is certain that they do not pass. Wherever the two could see a
value differently, such as letters outside ASCII, a number kept as text or a list, the record is read. So this can be
slower than it might be, but it cannot change a result.

It looks at the JSON of one value as it is stored, not at the value, because that is the same text on PostgreSQL and SQLite.
"""
from __future__ import annotations

import json
import re
from collections.abc import Collection, Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from .conditions import number

OBJ = T.objects.c
MANY = 200  # values in one list; a longer one is only checked here
_DAY = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
# PostgreSQL cannot open JSON with one of these anywhere in it: the character 0, and half of a character that takes two.
# An emoji is written as two halves as well, so records with one are read too.
CANNOT_OPEN = r"\\u(0000|d[89a-f])"
_EMPTY = ("null", '""', "[]")


def findable(postgres: bool, name: str) -> bool:
    """Whether the database can look for a property of this name in the JSON of a record. SQLite does so by a path, and an older one
    compares it with the name as it is stored, where quotation marks, ``\\`` and letters outside ASCII are written in another way."""
    return postgres or json.dumps(name) == f'"{name}"'


def where(conn: Connection, maps: Mapping[str, Mapping[str, str] | None], tests: Iterable[tuple[str, str, Any]],
          calculated: Collection[str] = ()) -> Any | None:
    """What a record must be like to be worth reading, or None if the database cannot tell.

    ``maps`` holds the object types with the own names of their properties, as in ``interfaces.Target``, and ``tests``
    each condition as (property, op, value). A record that is only referred to is always read, because it is counted."""
    postgres = conn.dialect.name == "postgresql"
    known = [(p, op, v) for p, op, v in tests if p not in calculated and (op in ("is_set", "is_empty") or _asked(op, v))]
    if not known:
        return None
    kinds = []
    for type_id, names in maps.items():
        own = [(p if names is None else names.get(p), op, v) for p, op, v in known]
        kinds.append(sa.and_(OBJ.object_type_id == type_id, *(
            _one(postgres, name, op, v) for name, op, v in own if name is not None and findable(postgres, name))))
    worth = sa.or_(OBJ.is_stub, *kinds)
    return sa.case((sa.cast(OBJ.properties, sa.Text).op("~*")(CANNOT_OPEN), sa.true()), else_=worth) if postgres else worth


def _asked(op: str, value: Any) -> tuple[list[Decimal], list[str]] | None:
    """The numbers and the texts to look for, or None for a comparison that is left to ``compare``."""
    if op not in ("eq", "in", "gt", "gte", "lt", "lte"):
        return None
    numbers: list[Decimal] = []
    texts: list[str] = []
    for v in value if isinstance(value, list) else [value]:
        if (n := number(v)) is not None:
            numbers.append(n)
        elif _reads_as_number(str(v)):  # such as 1e40, which is compared as text, also with a number
            return None
        else:
            texts.append(str(v))
    if len(numbers) + len(texts) > MANY or (op not in ("eq", "in") and texts and not _DAY.match(texts[0])):
        return None
    return numbers, texts


def _reads_as_number(v: str) -> bool:
    try:
        Decimal(v.replace(",", "").strip())
    except InvalidOperation:
        return False
    return True


def _one(postgres: bool, name: str, op: str, value: Any) -> Any:
    path = name if postgres else f'$."{name}"'
    raw = sa.cast(OBJ.properties.op("->")(sa.literal(path, sa.String)), sa.Text)
    if op == "is_set":
        return raw.not_in(_EMPTY)
    if op == "is_empty":
        return sa.or_(raw.is_(None), raw.in_(_EMPTY))
    numbers, texts = _asked(op, value) or ([], [])
    plain = raw.collate("C") if postgres else raw  # the same order and the same small letters whatever the server's language
    size = sa.func.octet_length(raw) if postgres else sa.func.length(sa.cast(raw, sa.LargeBinary))
    unsure = sa.or_(raw.contains("\\u", autoescape=True), size != sa.func.length(raw))  # other letters than a to z have small forms of their own
    text: Any
    amount: Any
    # An exact number on PostgreSQL. SQLite has none, and rounds both sides alike, which can only let more through.
    n = sa.cast(raw, sa.Numeric if postgres else sa.Float)
    to = [sa.literal(x, sa.Numeric) if postgres else sa.literal(float(x), sa.Float) for x in numbers]
    if op in ("eq", "in"):
        text = sa.true() if numbers else sa.func.lower(plain).in_([json.dumps(t.casefold()) for t in texts])
        amount = n.in_(to) if to else sa.false()
    elif numbers:
        text, amount = sa.true(), n >= to[0] if op in ("gt", "gte") else n <= to[0]
    else:  # two dates: their days are enough to leave most out
        day = sa.func.substr(plain, 2, 10)
        text, amount = day >= texts[0][:10] if op in ("gt", "gte") else day <= texts[0][:10], sa.false()
    first = sa.func.substr(raw, 1, 1)
    return sa.case((sa.or_(raw.is_(None), raw == "null"), sa.false()), (first == '"', sa.or_(text, unsure)),
                   (first.in_([*"-0123456789"]), amount), else_=sa.true())
