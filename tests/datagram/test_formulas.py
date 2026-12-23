"""Metrics worked out from other metrics: every part stays visible, hidden parts hide the whole, and nothing loops."""
from __future__ import annotations

import pytest

from .test_actions import _mcp
from .test_past import _day
from .test_past import w as w  # noqa: PLC0414  the fixture


@pytest.fixture
def b(w):
    """Everything billed (350), and what customers sent back (30, with one amount missing)."""
    w.rows("credit_notes.csv", "credit_note_id,credit,status\nCN1,10,open\nCN2,20,paid\nCN3,,paid\n")
    w.note = next(t for t in w.get("ontology")["object_types"] if t["name"] == "CreditNote")
    w.metric(name="billed", title="Total billed", conditions=[])
    w.metric(name="returned", title="Credit notes", object_type_id=w.note["id"], property="credit", conditions=[])
    return w


def _net(w, status=200, **over):
    body = {"kind": "metric", "name": "net", "title": "Net billed", "object_type_id": w.inv["id"], "aggregate": "sum",
            "property": "amount", "minus": ["returned"], **over}
    return w.call("PUT", "measures", body, status)


def _result(w, name="net", client=None):
    return w.get(f"measures/{name}", client)["result"]


def test_one_metric_less_another(b):
    _net(b)
    r = _result(b)
    part, = r["parts"]
    assert (r["value"], r["own"]) == (320, 350)
    assert (part["role"], part["title"], part["value"], part["left_out"]) == ("minus", "Credit notes", 30, {"no_value": 1})
    assert not [k for k in r if k.startswith("_")]
    said = b.call("POST", "ask", {"question": "what is the net billed?"})["answer"]
    assert said == "Net billed: 320, which is 350 minus 30 (Credit notes). 1 were left out because their value is missing or not a number."
    assert _mcp(b)("datagram_measures", name="net")[0]["measures"][0]["summary"] == said


def test_add_take_away_then_divide(b):
    b.metric(name="open_only", title="Open amount")
    _net(b, plus=["open_only"], over="billed", percent=True)
    r = _result(b)
    assert (r["divided"], r["value"]) == (620, 1.771429)  # (350 + 300 - 30) / 350
    said = b.call("POST", "ask", {"question": "what is the net billed?"})["answer"]
    assert "177.14%, which is 350 plus 300 (Open amount) minus 30 (Credit notes), all divided by 350 (Total billed)." in said


def test_a_formula_can_use_a_formula(b):
    _net(b)
    b.metric(name="share_kept", title="Share kept", conditions=[], minus=["returned"], over="net")
    assert _result(b, "share_kept")["value"] == 1
    b.call("DELETE", "measures/returned", status=409)


def test_nothing_to_add_up_is_zero_but_a_missing_average_is_not(b):
    none = [{"property": "status", "op": "eq", "value": "lost"}]
    b.metric(name="lost", title="Lost", conditions=none)
    _net(b, minus=["lost"])
    r = _result(b)
    assert (r["value"], r["parts"][0]["value"]) == (350, None)
    assert "350 minus nothing (Lost)" in b.call("POST", "ask", {"question": "what is the net billed?"})["answer"]
    b.metric(name="lost", title="Lost", aggregate="avg", conditions=none)
    assert _result(b)["value"] is None


def test_groups_are_worked_out_one_by_one(b):
    b.metric(name="open_only", title="Open amount")
    _net(b, minus=["open_only"], group_by="status")
    assert {g["group"]: g["value"] for g in _result(b)["groups"]} == {"open": 0, "paid": 50}
    assert "other objects" in _net(b, 422, group_by="status")["detail"]


def test_a_formula_has_a_past(b):
    b.settle(12)
    b.edit("i1", "amount", 500)
    b.settle(4)
    _net(b)
    v = b.values("net")
    assert (v[_day(12)], v[_day(5)], v[_day(4)], v[_day(0)]) == (320, 320, 720, 720)
    assert _day(13) not in v  # the credit notes were not known yet, so the net was not either


def test_what_cannot_be_combined(b):
    _net(b)
    _net(b, 422, minus=["net"])
    _net(b, 422, plus=["returned"])
    assert "no metric named" in _net(b, 422, minus=["missing"])["detail"]
    b.metric(name="share", title="Share", over="billed")
    assert "itself divided" in _net(b, 422, minus=["share"])["detail"]
    b.metric(name="gross", title="Gross", conditions=[], plus=["net"])
    assert "cannot use the other" in _net(b, 422, minus=["gross"])["detail"]
    assert "uses this metric" in _net(b, 409, over="billed")["detail"]
    for i in range(1, 11):
        b.metric(name=f"step_{i}", title=f"Step {i}", conditions=[], plus=[f"step_{i - 1}" if i > 1 else "billed"])
    assert "more than 10" in _net(b, 422, minus=["step_10"])["detail"]


def test_a_hidden_part_hides_the_whole(b):
    _net(b)
    b.metric(name="deep", title="Deep", conditions=[], plus=["net"])
    viewer = b.member("viewer@example.com", "viewer")
    b.call("PUT", f"ontology/types/{b.note['id']}/visibility", {"property": "credit", "visible_to": "editor"})
    for name in ("net", "deep"):
        item = b.get(f"measures/{name}", viewer)
        assert item["result"] is None and "hidden" in item["problem"]
        b.call("GET", f"measures/{name}/history", status=403, client=viewer)


def test_two_currencies_are_flagged(b):
    b.rows("bills.csv", "bill_id,amount,currency\nB1,10,INR\nB2,20,USD\n")
    bill = next(t for t in b.get("ontology")["object_types"] if t["name"] == "Bill")
    for name, code in (("in_inr", "INR"), ("in_usd", "USD")):
        b.metric(name=name, title=f"Bills in {code}", object_type_id=bill["id"],
                 conditions=[{"property": "currency", "op": "eq", "value": code}], **({"plus": ["in_inr"]} if code == "USD" else {}))
    assert _result(b, "in_usd")["warning"] == "This puts together amounts in INR, USD"


def test_what_uses_a_type_looks_through_every_part(b):
    _net(b)
    b.metric(name="deep", title="Deep", conditions=[], plus=["net"])
    found = str(b.get(f"ontology/types/{b.note['id']}/usage"))
    assert "through Credit notes" in found and "'deep'" in found
    fid = next(f["id"] for f in b.get("files")["items"] if f["filename"] == "credit_notes.csv")
    moved = {m["name"]: (m["before"], m["after"]) for m in b.get(f"files/{fid}/impact")["measures"]}
    assert moved["net"] == (320, 350) and moved["deep"] == (670, 700)


def test_a_plain_metric_is_saved_as_before(b):
    item = b.get("measures/billed")
    assert "plus" not in item and "minus" not in item


# ------------------------------------------------------------------ multiplying on each object
@pytest.fixture
def lines(w):
    """Stock worth 2 x 10.5 + 3 x 4 = 33. One line has no price, and one has words for a quantity."""
    w.rows("stock_items.csv", "stock_item_id,quantity,unit_price,city\nS1,2,10.5,Pune\nS2,3,4,Delhi\nS3,5,,Pune\nS4,many,7,Pune\n")
    w.stock = next(t for t in w.get("ontology")["object_types"] if t["name"] == "StockItem")
    return w


def _stock(w, status=200, **over):
    return w.call("PUT", "measures", {"kind": "metric", "name": "stock", "title": "Value of stock", "object_type_id": w.stock["id"],
                                      "aggregate": "sum", "property": "quantity", "times": "unitPrice", **over}, status)


def test_each_object_is_multiplied_before_adding_up(lines):
    w = lines
    _stock(w, group_by="city")
    r = w.get("measures/stock")["result"]
    assert (r["value"], r["objects_used"], r["left_out"]) == (33, 2, {"no_value": 1, "not_a_number": 1})
    assert {g["group"]: g["value"] for g in r["groups"]} == {"Pune": 21, "Delhi": 12}
    _stock(w)
    assert {o["title"]: o["value"] for o in w.get("measures/stock")["result"]["objects"]} == {"S1": 21, "S2": 12}
    said = w.call("POST", "ask", {"question": "what is the value of stock?"})["answer"]
    assert said.startswith("Value of stock: 33, from 2 StockItem object(s), each quantity times unitPrice.")
    _stock(w, aggregate="avg")
    assert w.get("measures/stock")["result"]["value"] == 16.5


def test_what_cannot_be_multiplied(lines):
    for over in ({"times": "nothing"}, {"aggregate": "count_distinct"}, {"aggregate": "count", "property": None}):
        _stock(lines, 422, **over)
    lines.call("PUT", "measures", {"kind": "rule", "name": "low", "title": "Low stock", "object_type_id": lines.stock["id"],
                                   "times": "quantity", "conditions": [{"property": "city", "op": "is_set"}]}, 422)


def test_the_second_property_is_followed_like_the_first(lines):
    w = lines
    _stock(w)
    w.call("POST", f"ontology/types/{w.stock['id']}/rename-property", {"property": "unitPrice", "to": "price"})
    m = w.get("measures/stock")
    assert (m["times"], m["result"]["value"]) == ("price", 33)
    assert "multiplies by it" in str(w.get(f"ontology/types/{w.stock['id']}/usage"))
    viewer = w.member("v@example.com", "viewer")
    w.call("PUT", f"ontology/types/{w.stock['id']}/visibility", {"property": "price", "visible_to": "editor"})
    seen = w.get("measures/stock", viewer)
    assert seen["result"] is None and "hidden" in seen["problem"]
