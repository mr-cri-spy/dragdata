"""Conditions that the database looks at first: it may let too much through, and never leave out a record that passes."""
from __future__ import annotations


import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import measures as M
from dragdata.datagram import narrow
from dragdata.datagram.conditions import compare

from .test_measures import w  # noqa: F401

STORED = [None, "", [], {}, True, False, 0, 5, -5, 5.0, 5.25, 0.1, 1e-7, 1e30, 1e40, 9007199254740993, 12345678901234567890123, "5", "5.00", " 5 ", "1,234.5",
          1234.5, "1e40", "1e+40", "٣", 3, "open", "Open", "OPEN ", "open\n", 'a "b"', "a\\b", "a\\u0041", "straße", "STRASSE", "ſtrasse", "É", "é", "K", "k", "İ",
          "true", "null", "[]", "nan", "Infinity", "2026-01-01", "2026-01-01T10:00:00Z", "2026-01-02", "2025-12-31", "9", "abc", "a\x00b", "\ud83d\ude00", "\ud800",
          ["open", 5], ["2026-01-05"], [None], {"city": "open"}, [{"city": "Open", "n": 7}], "%", "_", "/", "a/b", "\x7f"]
ASKED = [v for v in STORED if isinstance(v, (str, bool, int, float)) and v != ""] + ["1e-400", 10**29, 1e29, "0.1000000000000000055", "2026-01-01xyz"]


def _fill(conn, c) -> None:
    now = T.now()
    row = {"workspace_id": c.ws, "object_type_id": c.inv["id"], "conflicts": [], "status": "active", "version": 1, "source_count": 0,
           "is_stub": False, "created_at": now, "updated_at": now}
    conn.execute(T.objects.insert(), [{**row, "id": f"o{i}", "key_value": f"k{i}", "title": "x", "properties": {"it's a": v}} for i, v in enumerate(STORED)])
    conn.execute(T.objects.insert(), [{**row, "id": "none", "key_value": "none", "title": "x", "properties": {}}])


def _found(conn, c, tests, maps=None, **more) -> set[str]:
    worth = narrow.where(conn, maps or {c.inv["id"]: None}, tests, **more)
    return {*conn.execute(sa.select(T.objects.c.id).where(T.objects.c.title == "x", *([] if worth is None else [worth]))).scalars()}


def test_nothing_that_passes_is_left_out(w):  # noqa: F811
    values = {**{f"o{i}": v for i, v in enumerate(STORED)}, "none": None}
    asked = [(op, v) for op in ("eq", "ne", "gt", "gte", "lt", "lte") for v in ASKED] + [("is_set", None), ("is_empty", None)] + [
        (op, v) for op in ("in", "not_in") for v in ([], ["open", "abc"], ["open", 5], [5, 0.1], ["É", "1e40"])] + [("like", "aaaa")]
    with w.dg.rt.engine.begin() as conn:
        _fill(conn, w)
        for op, right in asked:
            passes = {i for i, v in values.items() if compare(v, op, right)}
            missed = passes - _found(conn, w, [("it's a", op, right)])
            assert not missed, (op, right, [values[i] for i in missed])


def test_most_of_what_does_not_pass_is_not_read(w):  # noqa: F811
    with w.dg.rt.engine.begin() as conn:
        _fill(conn, w)
        at = {repr(v): f"o{i}" for i, v in enumerate(STORED)}
        texts = _found(conn, w, [("it's a", "eq", "open")])
        assert {at["'open'"], at["'Open'"]} <= texts and not texts & {at["'abc'"], at["5"], at["''"], at["'2026-01-01'"], "none"}
        assert not _found(conn, w, [("it's a", "gt", 6)]) & {at["5"], at["-5"], at["0.1"], "none"}
        assert not _found(conn, w, [("it's a", "gte", "2026-01-01")]) & {at["'2025-12-31'"], at["5"], "none"}
        unopened = {at[repr(v)] for v in ("a\x00b", "\ud83d\ude00", "\ud800")} if conn.dialect.name == "postgresql" else set()
        assert _found(conn, w, [("it's a", "is_empty", None)]) - unopened == {at["None"], at["''"], at["[]"], "none"}
        # A formula, a name that would end the path early on SQLite, and a type that has no such property are left to the check in Python.
        everything = {f"o{i}" for i in range(len(STORED))} | {"none"}
        assert _found(conn, w, [("it's a", "gt", 6)], calculated={"it's a"}) == everything
        nobody = _found(conn, w, [("nothing", "gt", 6)])
        assert _found(conn, w, [('it"s', "gt", 6)]) == (nobody if conn.dialect.name == "postgresql" else everything) and nobody < everything
        assert _found(conn, w, [("size", "gt", 6)], {w.inv["id"]: {}}) == everything
        assert _found(conn, w, [("size", "gt", 6)], {w.inv["id"]: {"size": "it's a"}}) == _found(conn, w, [("it's a", "gt", 6)])


@pytest.mark.parametrize("over", [{}, {"conditions": [{"property": "status", "op": "eq", "value": "OPEN"}]},
                                  {"conditions": [{"property": "amount", "op": "gt", "value": 50}, {"property": "status", "op": "in", "value": ["open", "paid"]}]},
                                  {"conditions": [{"property": "dueDate", "op": "lt", "days_from_today": 0}]},
                                  {"conditions": [{"property": "amount", "op": "is_empty"}]}])
def test_a_metric_is_the_same_with_and_without(w, over, monkeypatch):  # noqa: F811
    d = M.MeasureDefinition(**{"kind": "metric", "name": "counted", "title": "Counted", "aggregate": "count", "object_type_id": w.inv["id"], **over})
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.objects.update().where(sa.func.upper(T.objects.c.key_value) == "I2").values(is_stub=True))  # it is counted as left out either way
        quick = M.evaluate(conn, w.ws, d)
        read = []
        monkeypatch.setattr(narrow, "where", lambda *a, **k: read.append(a))
        slow = M.evaluate(conn, w.ws, d)
    assert read and {**quick, "as_of": 0} == {**slow, "as_of": 0} and quick["left_out"] == {"referenced_only": 1}
