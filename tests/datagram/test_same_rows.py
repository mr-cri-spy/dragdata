"""Rows without a key of their own, such as order lines, can be the same and still both count."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from .test_knowledge import Two

LINES = "order_id,product_id,quantity\nO1,P1,2\nO1,P1,2\nO1,P2,5\nO2,P1,3\n"


@pytest.fixture
def w(dg, monkeypatch):
    x = Two(dg, monkeypatch)
    x.load("orders.csv", "order_id,city\nO1,Pune\nO2,Delhi\n")
    x.load("products.csv", "product_id,name\nP1,Bolt\nP2,Nut\n")
    x.load("order_lines.csv", LINES)
    return x


def quantities(w):
    o, t = T.objects.c, T.object_types.c
    with w.dg.rt.engine.connect() as conn:
        rows = conn.execute(sa.select(o.properties).join(T.object_types, t.id == o.object_type_id).where(
            t.name == "Line", o.status == "active", o.workspace_id == w.ws)).scalars().all()
    return sorted(p["quantity"] for p in rows)


def findings(w, name):
    d = T.datasets.c
    with w.dg.rt.engine.connect() as conn:
        found = conn.execute(sa.select(d.quality).where(d.workspace_id == w.ws, d.name == name).order_by(d.created_at.desc())).scalars().first()
    return {q["code"]: q["message"] for q in found}


def test_two_rows_that_are_the_same_both_count_and_the_owner_is_told(w):
    assert quantities(w) == [2, 2, 3, 5]
    told = findings(w, "order_lines")
    assert list(told) == ["REPEATED_ROWS"] and told["REPEATED_ROWS"].startswith("1 row(s)")
    with w.dg.rt.engine.connect() as conn:  # they are not offered as one thing entered twice
        assert not conn.execute(sa.select(sa.func.count()).select_from(T.review_tasks).where(
            T.review_tasks.c.kind == "duplicate")).scalar_one()


def test_a_newer_file_with_one_copy_less_takes_one_away(w):
    w.load("order_lines.csv", LINES.replace("O1,P1,2\n", "", 1))
    assert quantities(w) == [2, 3, 5] and findings(w, "order_lines") == {}
    w.load("order_lines.csv", LINES + "O1,P1,2\n")
    assert quantities(w) == [2, 2, 2, 3, 5]
    assert findings(w, "order_lines")["REPEATED_ROWS"].startswith("2 row(s)")


def test_the_same_rows_in_another_file_count_once_and_the_owner_is_told(w):
    w.load("order_lines_copy.csv", LINES + "O2,P2,9\n")
    assert quantities(w) == [2, 2, 3, 5, 9]
    assert findings(w, "order_lines_copy")["ROWS_ALREADY_LOADED"].startswith("4 row(s)")


def test_a_table_with_a_key_says_nothing_of_this(w):
    assert findings(w, "orders") == findings(w, "products") == {}
