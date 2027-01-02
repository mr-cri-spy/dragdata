"""Questions that compare two columns of the same record. All names and numbers are made up."""
from __future__ import annotations

import pytest

from .conftest import says
from .test_asked_numbers import H, Asker, table

STOCK = [("Copper Wire", 5, 10, 8), ("LED Bulb", 40, 10, 60), ("Switch", 10, 10, 3), ("Fan Regulator", 2, "", 4), ("Junction Box", 7, 9, 7)]
ACCOUNTS = [("Asha Stores", 900, 500), ("Balaji Traders", 100, 500), ("Chetan Electricals", 700, 650)]


@pytest.fixture
def s(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Stock Summary.csv", "Item Name,Closing Qty,Reorder Level,Minimum Stock", STOCK),
                   table("Customers.csv", "Customer Name,Outstanding,Credit Limit", ACCOUNTS)])
    return Asker(dg, ws)


@pytest.mark.parametrize("question, value, names", [
    ("items below reorder level", 2, {"Copper Wire", "Junction Box"}),
    ("Which items are below their reorder level?", 2, {"Copper Wire", "Junction Box"}),
    ("closing qty below reorder level", 2, {"Copper Wire", "Junction Box"}),
    ("items at most reorder level", 3, {"Copper Wire", "Junction Box", "Switch"}),
    ("items below their minimum stock", 3, {"Copper Wire", "LED Bulb", "Fan Regulator"}),
    ("items below minimum stock", 3, {"Copper Wire", "LED Bulb", "Fan Regulator"}),
    ("closing qty above minimum stock", 1, {"Switch"}),
    ("customers above credit limit", 2, {"Asha Stores", "Chetan Electricals"}),
    ("which customers exceed their credit limit", 2, {"Asha Stores", "Chetan Electricals"}),
    ("who is over the credit limit", 2, {"Asha Stores", "Chetan Electricals"})])
def test_the_records_are_named(s, question, value, names):
    got = s.ask(question)
    assert got["worked_out"]["value"] == value and {n["title"] for n in got["nodes"]} == names, got["answer"]
    assert all(n in got["answer"] for n in names) and not got["worked_out"]["can_keep"]


def test_the_answer_shows_both_numbers_and_who_lacks_one(s):
    said = s.ask("items below reorder level")["answer"]
    assert "Copper Wire (5, reorder level 10)" in said and "where closing qty is below reorder level" in said
    assert "1 more" in said and "lack one of the two numbers" in said and "Fan Regulator" not in said


def test_a_count_and_a_total(s):
    assert s.value("how many items are below reorder level") == 2
    assert s.value("total closing qty of items below reorder level") == 12
    assert s.value("total outstanding of customers above credit limit") == 1600


def test_a_column_that_is_not_there_gives_no_number(s):
    assert "worked_out" not in s.ask("items below jupiter level")
    assert "worked_out" not in s.ask("total closing qty of items below jupiter level")


def test_several_that_fit_are_asked_about(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Stock Summary.csv", "Item Name,Opening Qty,Closing Qty,Reorder Level", [("Copper Wire", 50, 5, 10), ("LED Bulb", 4, 40, 10)])])
    a = Asker(dg, ws)
    got = a.ask("items below reorder level")
    assert "worked_out" not in got and "opening qty" in got["answer"] and "closing qty" in got["answer"]
    assert a.value("items with closing qty below reorder level") == 1


def test_rows_without_a_name_are_told_by_their_texts(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Stock.csv", "Item,Godown,Qty,Reorder Level", [("Resin", "Main", 1250, 500), ("Resin", "Annex", 150, 200), ("Bucket", "Main", 420, 500)])])
    said = Asker(dg, ws).ask("items below reorder level")["answer"]
    assert "row:" not in said and "Annex" in said and "Bucket" in said and "1,250" not in said


def test_items_can_be_named_beside_what_it_is_split_by(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Stock.csv", "Item,Godown,Qty,Reorder Level", [("Resin", "Main", 1250, 500), ("Resin", "Annex", 150, 200), ("Bucket", "Main", 420, 500)])])
    a = Asker(dg, ws)
    assert dict(a.groups("total qty of items by godown")) == {"Main": 1670, "Annex": 150}
    assert dict(a.groups("total qty of items below reorder level by godown")) == {"Main": 420, "Annex": 150}


@pytest.mark.parametrize("hidden", ["creditLimit", "outstanding"])
def test_a_hidden_side_is_neither_used_nor_named(s, hidden):
    types = {t["name"]: t for t in s.c.get(f"/api/dg/workspaces/{s.ws}/ontology").json()["object_types"]}
    r = s.c.put(f"/api/dg/workspaces/{s.ws}/ontology/types/{types['Customer']['id']}/visibility", json={"property": hidden, "visible_to": "owner"}, headers=H)
    assert r.status_code == 200, r.text
    viewer = s.dg.new_user("viewer@example.com")
    r = s.c.post(f"/api/dg/workspaces/{s.ws}/members", json={"email": "viewer@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 200, r.text
    for question in ("customers above credit limit", "customers where outstanding is above credit limit", "total outstanding of customers above credit limit"):
        got = s.ask(question, viewer)
        assert "worked_out" not in got and not says("650", str(got)) and not says("900", str(got)), got["answer"]
    assert s.value("customers above credit limit") == 2


ROWS = [("Copper Wire", "Main", 5, 10, 100), ("LED Bulb", "Annex", 8, 10, 250), ("Switch", "Main", 50, 10, 900)]


@pytest.mark.parametrize("question, value", [
    ("total amount of items with closing qty below reorder level", 350),
    ("total closing qty of items with closing qty below reorder level", 13),
    ("total reorder level of items with closing qty below reorder level", 20),
    ("total closing qty below reorder level", 13),
    ("total closing qty of items below reorder level", 13)])
def test_what_is_added_up_is_not_what_is_compared(dg, question, value):
    ws = dg.workspace()
    dg.upload(ws, [table("Stock.csv", "Item,Godown,Closing Qty,Reorder Level,Amount", ROWS)])
    assert Asker(dg, ws).value(question) == value


@pytest.mark.parametrize("question", ["items below reorder level by godown", "which items are below their reorder level by godown", "how many items below reorder level by godown"])
def test_records_can_be_counted_by_what_is_asked_for(dg, question):
    ws = dg.workspace()
    dg.upload(ws, [table("Stock.csv", "Item,Godown,Closing Qty,Reorder Level,Amount", ROWS)])
    assert dict(Asker(dg, ws).groups(question)) == {"Main": 1, "Annex": 1}


def test_a_column_is_taken_by_its_own_name_before_one_that_means_the_same(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Stock.csv", "Item,Opening Quantity,Opening Qty,Reorder Level", [("Resin", 5, 50, 10), ("Bucket", 50, 5, 10)])])
    a = Asker(dg, ws)
    assert [n["title"] for n in a.ask("items with opening qty below reorder level")["nodes"]] == ["Bucket"]
    assert [n["title"] for n in a.ask("items with opening quantity below reorder level")["nodes"]] == ["Resin"]
    assert "worked_out" not in a.ask("items with opening units below reorder level")


def test_long_names_can_be_compared(dg):
    ws = dg.workspace()
    left, right = (w + "x" * 60 for w in ("stock", "level"))
    dg.upload(ws, [table("Stock.csv", f"Item,{left},{right}", [("Resin", 5, 10), ("Bucket", 50, 10)])])
    assert Asker(dg, ws).value(f"items with {left} below {right}") == 1
