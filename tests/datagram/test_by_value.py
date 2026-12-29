"""Records that are alike are read once: the result is the same as when every record is looked at."""
from __future__ import annotations

import random

import pytest
import sqlalchemy as sa

from dragdata.datagram import by_value, narrow
from dragdata.datagram import db as T
from dragdata.datagram import formulas as F
from dragdata.datagram import interfaces as I
from dragdata.datagram import measures as M
from dragdata.datagram.row_limits import Rows

from .test_measures import w  # noqa: F401
from .test_narrow import STORED

NUMBERS = [0, -0.0, 5, -5, 5.25, 0.1, 0.2, "0.10", "-0.3", "00012", ".5", "5.", "1,234.5", " 7 ", "+3", 99999999999999, "99999999999999", 123456789012345, "0.1234567890123456789",
           1e-7, 1e22, 1e29, "81066.00", "81066.0"]
TYPED = [{"property": "amount", "op": op, "value": v} for op in ("eq", "ne", "gt", "gte", "lt", "lte") for v in (5, 0.1, "5.0", "-0.3", True, "abc", "81066")]


@pytest.fixture
def many(w):  # noqa: F811
    """400 invoices with odd values, many of them the same."""
    pick, now = random.Random(7), T.now()
    def one() -> dict:
        some = {"amount": pick.choice(pick.choice([NUMBERS, NUMBERS, STORED])), "status": pick.choice(["open", "Open", "paid", None, "", 5, "5", ["open", "late"]]),
                "currency": pick.choice(["INR", "INR", "inr", "USD", None]), "qty": pick.choice([1, 2, 2.5, "3", "x", None, *STORED[:12]]),
                "dueDate": pick.choice(["2026-01-05", "2026-01-31", "2026-03-01", "2026-03-01T10:00:00", "soon", None, 20260101])}
        return {k: v for k, v in some.items() if pick.random() > 0.05}
    with w.dg.rt.engine.begin() as conn:
        kind = conn.execute(sa.select(T.object_types.c.properties).where(T.object_types.c.id == w.inv["id"])).scalar()
        conn.execute(T.object_types.update().where(T.object_types.c.id == w.inv["id"]).values(properties=[*kind, {"name": "qty", "type": "decimal"}]))
        conn.execute(T.objects.insert(), [{
            "id": f"o{i}", "workspace_id": w.ws, "object_type_id": w.inv["id"], "key_value": f"k{i}", "title": f"n{pick.randrange(50)}", "properties": one(), "conflicts": [],
            "status": "active" if i % 40 else "merged", "version": 1, "source_count": 1, "is_stub": i % 30 == 0, "created_at": now, "updated_at": now} for i in range(400)])
    return w


def _both(conn, w, monkeypatch, seen=M.EVERY_ROW, **over) -> dict:  # noqa: F811
    d = M.MeasureDefinition(**{"kind": "metric", "name": "alike", "title": "Alike", "object_type_id": w.inv["id"], **over})
    used = []
    with monkeypatch.context() as m:
        real = by_value.read
        m.setattr(by_value, "read", lambda *a: used.append(1) or real(*a))
        quick = M.evaluate(conn, w.ws, d, 5, seen=seen)
    with monkeypatch.context() as m:
        m.setattr(M, "_together", lambda *a: None)
        slow = M.evaluate(conn, w.ws, d, 5, seen=seen)
    assert used, over
    assert {**quick, "as_of": 0} == {**slow, "as_of": 0}, over
    return quick


RESULTS = [{"aggregate": "count"}, *({"aggregate": a, "property": p} for a in ("sum", "avg", "min", "max", "count_distinct") for p in ("amount", "qty")),
           {"aggregate": "sum", "property": "amount", "times": "qty"}, {"aggregate": "max", "property": "qty", "times": "qty"},
           {"aggregate": "percentile", "percentile": 50, "property": "amount"}, *({"aggregate": a, "property": "dueDate"} for a in ("min", "max", "avg"))]
SPLITS = [{}, {"group_by": "status"}, {"group_by": "currency"}, {"group_by": "dueDate", "group_every": "month"}, {"group_by": "amount", "group_width": 50000000000000000000000000000},
          {"group_by": "qty", "group_bands": [1, 2]}, {"group_by": "status", "then_by": "currency"}]


@pytest.mark.parametrize("split", SPLITS)
def test_every_result_is_the_same(many, monkeypatch, split):
    some = [[], [{"property": "status", "op": "eq", "value": "open"}], [{"property": "amount", "op": "gt", "value": 1}, {"property": "qty", "op": "lte", "value": 2}],
            [{"property": "amount", "op": "is_set"}, {"property": "dueDate", "op": "lt", "value": "2026-02-01"}]]
    with many.dg.rt.engine.begin() as conn:
        for result in RESULTS:
            for conditions in some:
                _both(conn, many, monkeypatch, **result, **split, conditions=conditions)


def test_every_comparison_is_the_same(many, monkeypatch):
    with many.dg.rt.engine.begin() as conn:
        for c in TYPED:
            _both(conn, many, monkeypatch, aggregate="count", conditions=[c])
            _both(conn, many, monkeypatch, aggregate="sum", property="amount", conditions=[c])


def test_only_the_records_that_someone_sees_count(many, monkeypatch):
    seen = Rows([{"object_type_id": many.inv["id"], "property": "currency", "values": ["USD"]}])
    with many.dg.rt.engine.begin() as conn:
        for r in conn.execute(sa.select(T.objects.c.id, T.objects.c.properties)).all():
            if r.properties.get("amount") in ("a\x00b", "\ud800"):  # PostgreSQL cannot look for a value in such a record
                conn.execute(T.objects.update().where(T.objects.c.id == r.id).values(properties={}))
        part = _both(conn, many, monkeypatch, seen, aggregate="count", group_by="currency")
        assert {g["group"] for g in part["groups"]} == {"USD"} and part["value"] < _both(conn, many, monkeypatch, aggregate="count")["value"]
        assert _both(conn, many, monkeypatch, Rows([]), aggregate="count")["value"] == 0


def test_types_that_name_a_property_differently(many, monkeypatch):
    other = next(t for t in many.onto["object_types"] if t["id"] != many.inv["id"])
    props = [{"name": "size", "type": "decimal"}, {"name": "kind", "type": "text"}, {"name": "extra", "type": "text"}]
    both = I.Target("if_x", "Thing", props, {many.inv["id"]: {"size": "amount", "kind": "status"}, other["id"]: {"kind": "name"}})
    monkeypatch.setattr(F, "target", lambda *a: both)
    with many.dg.rt.engine.begin() as conn:
        for conditions in ([], [{"property": "size", "op": "gte", "value": 5}], [{"property": "size", "op": "is_empty"}]):
            _both(conn, many, monkeypatch, aggregate="count", group_by="kind", conditions=conditions)
            _both(conn, many, monkeypatch, aggregate="sum", property="size", group_by="kind", conditions=conditions)
            _both(conn, many, monkeypatch, aggregate="count_distinct", property="extra", conditions=conditions)


def test_few_rows_come_from_the_database(many):
    """Which is the point of it. Without PostgreSQL every different amount is a row."""
    t = I.Target(many.inv["id"], "Invoice", many.inv["properties"], {many.inv["id"]: None})
    with many.dg.rt.engine.begin() as conn:
        now = T.now()
        conn.execute(T.objects.delete().where(T.objects.c.object_type_id == many.inv["id"]))
        conn.execute(T.objects.insert(), [{
            "id": f"p{i}", "workspace_id": many.ws, "object_type_id": many.inv["id"], "key_value": f"p{i}", "title": "x", "properties": {"amount": i / 4, "status": "open" if i % 2 else "paid"},
            "conflicts": [], "status": "active", "version": 1, "source_count": 1, "is_stub": False, "created_at": now, "updated_at": now} for i in range(300)])
        assert [*by_value.read(conn, many.ws, t, [], M.EVERY_ROW, None)] == [by_value.Alike(300, False, {})]
        rows = [*by_value.read(conn, many.ws, t, ["status"], M.EVERY_ROW, None, ["amount"], [("amount", "gte", 50)])]
        assert sum(r.n for r in rows) == 300 and len(rows) == (4 if conn.dialect.name == "postgresql" else 300)
        first = narrow.where(conn, t.maps, [("status", "eq", "open")])
        assert sum(r.n for r in by_value.read(conn, many.ws, t, ["status"], M.EVERY_ROW, first)) == 150
