"""Metrics and rules: right numbers, honest about what was left out, and traceable to objects."""
from __future__ import annotations

from datetime import timedelta

import pytest

from dragdata.datagram import db as T

from .conftest import H
from .test_actions import Client, _mcp


@pytest.fixture
def w(dg):
    c = Client(dg)
    day = T.now().date()
    old, new = (day - timedelta(days=40)).isoformat(), (day + timedelta(days=40)).isoformat()
    dg.upload(c.ws, [("invoices.csv", (
        "invoice_id,customer_id,amount,currency,status,due_date\n"
        f"I1,C1,100.10,INR,open,{old}\nI2,C1,200.20,INR,paid,{old}\nI3,C2,0.70,INR,open,{new}\n"
        f"I4,C2,,INR,open,{old}\nI5,,50,INR,Open,{old}\n").encode())])
    c.onto = c.get("ontology")
    c.inv = next(t for t in c.onto["object_types"] if t["name"] == "Invoice")
    return c


def _put(w, status=200, **over):
    body = {"kind": "metric", "name": "total_open", "title": "Total open amount", "object_type_id": w.inv["id"],
            "aggregate": "sum", "property": "amount", "conditions": [{"property": "status", "op": "eq", "value": "open"}], **over}
    return w.call("PUT", "measures", body, status)


def _count(**over):
    return {"aggregate": "count", "property": None, "conditions": [], **over}


def test_fixture_types(w):
    kinds = {p["name"]: p["type"] for p in w.inv["properties"]}
    assert kinds["amount"] == "decimal" and kinds["dueDate"] == "date"


def test_sum_is_exact_and_says_what_it_left_out(w):
    _put(w)
    r = w.get("measures/total_open")["result"]
    assert r["value"] == 150.8 and r["objects_used"] == 3 and r["left_out"] == {"no_value": 1}
    assert {o["key"] for o in r["objects"]} == {"i1", "i3", "i5"} and r["warning"] is None


def test_other_calculations_and_groups(w):
    for agg, want in (("avg", 87.75), ("min", 0.7), ("max", 200.2)):
        _put(w, aggregate=agg, conditions=[])
        assert w.get("measures/total_open")["result"]["value"] == want
    _put(w, aggregate="count_distinct", property="status", conditions=[])
    assert w.get("measures/total_open")["result"]["value"] == 2
    _put(w, **_count(group_by="currency"))
    assert w.get("measures/total_open")["result"]["groups"] == [{"group": "INR", "value": 5, "objects": 5}]


def test_mixed_currencies_are_flagged(w):
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,currency,status\nI9,C1,10,USD,open\n")])
    _put(w)
    assert "INR, USD" in w.get("measures/total_open")["result"]["warning"]
    _put(w, group_by="currency")
    r = w.get("measures/total_open")["result"]
    assert r["warning"] is None and {g["group"] for g in r["groups"]} == {"INR", "USD"}


def test_rules_use_dates_and_links(w):
    rule = {"kind": "rule", "title": "Overdue invoices", **_count()}
    _put(w, **{**rule, "name": "overdue", "conditions": [{"property": "dueDate", "op": "lt", "days_from_today": 0},
                                                       {"property": "status", "op": "ne", "value": "paid"}]})
    assert {o["key"] for o in w.get("measures/overdue")["result"]["objects"]} == {"i1", "i4", "i5"}
    link = next(lt["id"] for lt in w.onto["link_types"] if lt["source_type_id"] == w.inv["id"])
    _put(w, **{**rule, "name": "orphans", "title": "No customer", "conditions": [{"link_type_id": link, "op": "is_empty"}]})
    assert [o["key"] for o in w.get("measures/orphans")["result"]["objects"]] == ["i5"]
    _put(w, **{**rule, "name": "linked", "title": "One customer", "conditions": [{"link_type_id": link, "op": "eq", "value": 1}]})
    assert w.get("measures/linked")["result"]["value"] == 4


def test_ask_and_agents_give_the_saved_number(w):
    _put(w)
    r = w.call("POST", "ask", {"question": "What is the total open amount?"})
    assert "150.8" in r["answer"] and "3 Invoice" in r["answer"] and r["sources"] and "saved metric" in r["plan"][0]
    data, err = _mcp(w)("datagram_measures", name="total_open")
    assert not err and data["measures"][0]["result"]["value"] == 150.8 and len(data["measures"][0]["result"]["objects"]) == 3
    assert _mcp(w)("datagram_measures", name="nope")[1]
    assert "150.8" not in w.call("POST", "ask", {"question": "how many invoices"})["answer"]


def test_suggestions_come_from_the_data_and_can_be_saved(w):
    got = w.get("measures/suggestions")["items"]
    titles = {s["definition"]["title"] for s in got}
    assert {"Total amount of invoices", "Invoices with no customer", "Invoices by status"} <= titles
    pick = next(s for s in got if s["definition"]["title"] == "Total amount of invoices")
    assert pick["result"]["value"] == 351
    w.call("POST", f"ontology/types/{w.inv['id']}/rename-property", {"property": "amount", "to": "total_amount"})
    assert "Total amount of invoices" in {s["definition"]["title"] for s in w.get("measures/suggestions")["items"]}
    w.call("PUT", "measures", {**pick["definition"], "property": "total_amount"})
    assert pick["definition"]["name"] not in {s["definition"]["name"] for s in w.get("measures/suggestions")["items"]}


def test_a_measure_whose_property_is_gone_says_so(w):
    _put(w)
    with w.dg.rt.engine.begin() as conn:
        props = [p for p in w.inv["properties"] if p["name"] != "amount"]
        conn.execute(T.object_types.update().where(T.object_types.c.id == w.inv["id"]).values(properties=props))
    m = w.get("measures")["items"][0]
    assert m["result"] is None and "'amount'" in m["problem"]


@pytest.mark.parametrize("over", [
    {"property": None}, {"aggregate": "count"}, {"property": "ghost"}, {"group_by": "ghost"}, {"aggregate": "eval"},
    {"conditions": [{"property": "status", "op": "eq"}]}, {"conditions": [{"op": "is_set"}]},
    {"conditions": [{"link_type_id": "lt_ghost", "op": "is_set"}]}, {"kind": "rule"},
    {"conditions": [{"property": "status", "op": "in", "value": "open"}]}])
def test_bad_definitions_are_refused(w, over):
    _put(w, 422, **over)


def test_roles_and_workspaces(w):
    _put(w)
    viewer = w.member("v@example.com", "viewer")
    assert w.get("measures", viewer)["items"][0]["result"]["value"] == 150.8
    w.call("DELETE", "measures/total_open", status=403, client=viewer)
    other = f"/api/dg/workspaces/{w.dg.workspace('Other')}/measures"
    assert w.c.get(other).json()["items"] == [] and w.c.get(f"{other}/total_open").status_code == 404
    body = {"kind": "metric", "name": "x_y", "title": "Count", "object_type_id": w.inv["id"]}
    assert w.c.put(other, json=body, headers=H).status_code == 404
    w.call("PUT", "measures", {**body, "name": "total_open", "kind": "rule",
                               "conditions": [{"property": "status", "op": "is_set"}]}, 409)
    w.call("DELETE", "measures/total_open")
    w.call("DELETE", "measures/total_open", status=404)
