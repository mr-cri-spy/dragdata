"""One way to search, used by the search page, object lists, the ask box and agents.

Every word of a query must be found, in any order, in an object's title, key or property values.
Words in "double quotes" stay together. Property names are not searched, ``%`` and ``_`` mean
themselves, and a value the reader may not see cannot be found. The best match comes first.

The words are matched by the database over the workspace's rows, with no index and no extension, so it
works the same on SQLite and PostgreSQL. ``docs/DATAGRAM_SEARCH.md`` has the measured times.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable
from difflib import SequenceMatcher
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection

from . import db as T
from .visibility import View

EDGE = "\"'(),;:.!?"
OBJ, REC = T.objects.c, T.records.c


def terms(q: str) -> list[str]:
    """The words and quoted phrases of a query, lower case, each once."""
    found = [phrase or word for phrase, word in re.findall(r'"([^"]+)"|(\S+)', q.lower())]
    cleaned = [" ".join(t.split()).strip(EDGE) for t in found]
    return list(dict.fromkeys(t for t in cleaned if t)) or [t for t in [q.lower().strip()] if t]


def has(text: Any, words: Iterable[str]) -> bool:
    low = str(text).lower()
    return all(w in low for w in words)


def row_has(values: dict | None, words: Iterable[str]) -> bool:
    cells = [_text(v).lower() for v in (values or {}).values()]
    return all(any(w in c for c in cells) for w in words)


def _text(v: Any) -> str:
    return v if isinstance(v, str) else "" if v is None else json.dumps(v, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- SQL
def _forms(word: str) -> set[str]:
    """SQLite's lower() only knows ASCII, so a letter such as É is looked for in both cases."""
    if word.isascii():
        return {word}
    return {"".join(c.lower() if c.isascii() else c for c in form) for form in (word, word.upper(), word.title())}


def _like(column: Any, word: str, before: str = "%", after: str = "%") -> Any:
    low = sa.func.lower(column)
    safe = [re.sub(r"([\\%_])", r"\\\1", form) for form in _forms(word)]
    return sa.or_(*(low.like(f"{before}{form}{after}", escape="\\") for form in safe))


def _in_values(conn: Connection, column: Any, word: str, owner: Any, hidden: dict[str, set[str]]) -> Any:
    """``word`` is in one of the JSON object's values, in a property the reader may see."""
    value: Any
    if conn.dialect.name == "postgresql":
        obj = sa.case((sa.func.json_typeof(column) == "object", column), else_=sa.text("'{}'::json"))
        cell = sa.func.json_each_text(obj).table_valued("key", "value")
        value = cell.c.value
    else:
        cell = sa.func.json_each(column).table_valued("key", "value", "type")
        value = sa.case((cell.c.type.in_(["true", "false"]), cell.c.type), else_=cell.c.value)
    seen = [sa.not_(sa.and_(owner == key, cell.c.key.in_(sorted(names)))) for key, names in hidden.items() if names]
    inside = sa.exists(sa.select(sa.literal(1)).select_from(cell).where(_like(value, word), *seen))
    # The stored text is cheap to scan and rules most rows out before their JSON is opened. It keeps
    # non-ASCII letters as \\u escapes, so both spellings are tried.
    raw = sa.func.lower(sa.cast(column, sa.String))
    stored = {f for form in _forms(word) for f in (form, json.dumps(form)[1:-1].lower())}
    maybe = sa.or_(*(raw.contains(f, autoescape=True) for f in sorted(stored)))
    return sa.case((maybe, inside), else_=sa.false())


def objects(conn: Connection, ws: str, q: str, view: View, *, values: bool = True) -> tuple[Any, list]:
    """(condition, order) that find and rank objects. ``values=False`` looks only at titles and keys."""
    words = terms(q)
    named = [sa.or_(_like(OBJ.title, w), _like(OBJ.key_value, w)) for w in words]
    found = [sa.or_(n, _in_values(conn, OBJ.properties, w, OBJ.object_type_id, view.hidden)) if values else n
             for w, n in zip(words, named)]
    whole = " ".join(words)
    rank = sa.case((sa.or_(_like(OBJ.key_value, whole, "", ""), _like(OBJ.title, whole, "", "")), 0),
                   (_like(OBJ.title, whole, "", "%"), 1),
                   (sa.and_(*(_like(sa.literal(" ") + OBJ.title, " " + w) for w in words)), 2),
                   (sa.and_(*named), 3), else_=4)
    where = sa.and_(OBJ.workspace_id == ws, OBJ.status == "active", *found) if words else sa.false()
    return where, [rank, OBJ.is_stub, sa.func.length(OBJ.title), OBJ.title, OBJ.id]


def find(conn: Connection, ws: str, q: str, view: View, limit: int, *, values: bool = True, within: Any = None) -> list:
    where, order = objects(conn, ws, q, view, values=values)
    query = sa.select(T.objects).where(where)
    if within is not None:
        query = query.where(within)
    return list(conn.execute(query.order_by(*order).limit(limit)))


def _current() -> Any:
    """Files whose content is still in force: not deleted, and not replaced by a newer version."""
    return sa.and_(T.files.c.deleted_at.is_(None), T.files.c.status != "SUPERSEDED")


def records(conn: Connection, ws: str, q: str, view: View, limit: int) -> list[dict]:
    query = (sa.select(REC.id, REC.dataset_id, REC.row_number, REC.object_id, REC.data, T.datasets.c.name.label("dataset"))
             .select_from(T.records.join(T.datasets, T.datasets.c.id == REC.dataset_id)
                          .join(T.files, T.files.c.id == REC.file_id))
             .where(REC.workspace_id == ws, _current(),
                    REC.dataset_id.not_in(view.tables), *(_in_values(conn, REC.data, w, REC.dataset_id, view.columns) for w in terms(q)))
             .limit(limit))
    return [{**r, "data": view.row(r["dataset_id"], r["data"])} for r in conn.execute(query).mappings()]


def passages(conn: Connection, ws: str, q: str, view: View, limit: int) -> list[dict]:
    words, b = terms(q), T.doc_blocks.c
    query = (sa.select(b.id, b.file_id, b.object_id, b.location, b.text, T.files.c.filename)
             .select_from(T.doc_blocks.join(T.files, T.files.c.id == b.file_id))
             .where(b.workspace_id == ws, _current(), b.file_id.not_in(view.files), *(_like(b.text, w) for w in words))
             .order_by(sa.case((_like(b.text, " ".join(words)), 0), else_=1), sa.func.length(b.text), b.id).limit(limit))
    return [{**r, "text": snippet(r["text"], words)} for r in conn.execute(query).mappings()]


def named(conn: Connection, table: Any, column: Any, q: str, limit: int, *where: Any) -> list[dict]:
    """Datasets or files by name."""
    query = sa.select(table).where(*where, *(_like(column, w) for w in terms(q)))
    return [dict(r) for r in conn.execute(query.order_by(sa.func.length(column), column).limit(limit)).mappings()]


def snippet(text: str, words: list[str], around: int = 90) -> str:
    low, whole = text.lower(), " ".join(words)
    at, size = low.find(whole), len(whole)
    if at < 0:
        at, size = min(((low.find(w), len(w)) for w in words if w in low), default=(0, 0))
    return text[max(0, at - around): at + size + around]


def did_you_mean(conn: Connection, ws: str, q: str) -> str | None:
    """The query with misspelt words replaced by the closest words in titles, when that finds something."""
    words = terms(q)
    if not words or len(words) > 6 or any(len(w) < 4 for w in words if w.isalpha()):
        return None
    vocabulary: set[str] = set()
    for title in conn.execute(sa.select(OBJ.title).where(OBJ.workspace_id == ws, OBJ.status == "active").limit(100_000)).scalars():
        vocabulary.update(re.findall(r"[^\W\d_]{3,}", title.lower()))
    better = [w if w in vocabulary or not w.isalpha() else _closest(w, vocabulary) for w in words]
    guess = " ".join(w for w in better if w)
    if None in better or better == words:
        return None
    return guess if find(conn, ws, guess, View(), 1, values=False) else None


def _closest(word: str, vocabulary: set[str]) -> str | None:
    m, best = SequenceMatcher(autojunk=False), (0.75, "")
    m.set_seq2(word)
    for other in vocabulary:
        if abs(len(other) - len(word)) > 2:
            continue
        m.set_seq1(other)
        if m.real_quick_ratio() >= best[0] and m.quick_ratio() >= best[0]:
            best = max(best, (m.ratio(), other))
    return best[1] or None
