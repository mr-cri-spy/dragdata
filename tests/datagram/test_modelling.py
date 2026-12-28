"""Types, properties and links written down by hand: files follow them, and what holds nothing can be deleted."""
from __future__ import annotations

import pytest

from .test_actions import Client, _mcp
from .test_drafts import _in, _show, _start

ASSET = {"name": "Assets", "description": "A thing we own", "key": "tag", "title": "label", "properties": [
    {"name": "label"}, {"name": "price", "type": "decimal", "description": "What we paid"}, {"name": "bought", "type": "date"}, {"name": "room"}]}


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.ed = c.member("ed@example.test", "editor")
    return c


def _types(w):
    return {t["name"]: t for t in w.get("ontology")["object_types"]}


def _props(t):
    return {p["name"]: p["type"] for p in t["properties"]}


def _asset(w, status=200, **over):
    return w.call("PUT", "ontology/types", {**ASSET, **over}, status, w.ed)


def _link(w, a, b, name="held by", status=200, **more):
    return w.call("PUT", "ontology/links", {"name": name, "source_type_id": a, "target_type_id": b, **more}, status, w.ed)


def _all(w, kind):
    return {o["key"]: w.get(f"objects/{o['id']}")["object"] for o in w.get("objects?size=100")["items"] if o["type"] == kind}


def _linked(w):
    return {lt["name"]: lt for lt in w.get("ontology")["link_types"]}


def test_a_type_is_there_before_any_file(w):
    made = _asset(w)
    t = _types(w)["Asset"]
    assert made["id"] == t["id"] and made["name"] == "Asset", "one record is an Asset"
    assert (t["key_property"], t["title_property"], t["status"], t["origin"], t["object_count"]) == ("tag", "label", "approved", "by hand", 0)
    assert _props(t) == {"tag": "text", "label": "text", "price": "decimal", "bought": "date", "room": "text"}
    assert next(p for p in t["properties"] if p["name"] == "price")["description"] == "What we paid"
    assert w.get("ontology")["versions"][0]["change"]["type"] == "Asset"
    seen = next(x for x in _mcp(w)("datagram_ontology")[0]["object_types"] if x["name"] == "Asset")
    assert {"name": "price", "type": "decimal", "description": "What we paid"} in seen["properties"]
    assert "What we paid" in w.c.get(f"/api/dg/workspaces/{w.ws}/ontology/export?format=ttl").text


def test_what_makes_no_sense_is_refused(w):
    _asset(w)
    _asset(w, 409)
    _asset(w, 409, name="customer")
    _asset(w, 422, name="!!")
    _asset(w, 422, name="Room", title="colour")
    _asset(w, 422, name="Room", key="no spaces please")
    _asset(w, 422, name="Room", properties=[{"name": "a"}, {"name": "A"}], title=None)
    _asset(w, 422, name="Room", properties=[{"name": "name"}], title=None)
    w.call("PUT", "ontology/types", {**ASSET, "name": "Room"}, 403, w.member("v@example.test", "viewer"))


def test_a_file_follows_the_type(w):
    _asset(w)
    w.dg.upload(w.ws, [("assets.csv", b"serial_no,tag,label,price,bought,room\nS1,A1,Laptop,1200,2026-01-05,7\nS2,A2,Desk,300,2026-02-01,8\n")])
    got, t = _all(w, "Asset"), _types(w)["Asset"]
    assert set(got) == {"a1", "a2"}, "the tag identifies it, not the first unique number"
    assert got["a1"]["title"] == "Laptop" and got["a1"]["properties"]["room"] == "7", "a room was said to be a text"
    assert got["a1"]["properties"]["price"] == 1200.0 and t["key_property"] == "tag"
    assert _props(t)["room"] == "text" and _props(t)["price"] == "decimal"


def test_a_file_that_calls_the_key_something_else_fills_it_in(w):
    _asset(w)
    w.dg.upload(w.ws, [("assets.csv", b"asset_id,label\nA1,Laptop\nA2,Desk\n"),
                       ("repairs.csv", b"repair_id,asset_id,cost\nR1,A1,50\nR2,A3,20\n")])
    got = _all(w, "Asset")
    assert set(got) == {"a1", "a2", "a3"} and got["a1"]["properties"] == {"tag": "A1", "label": "Laptop"}
    assert "assetId" not in _props(_types(w)["Asset"]) and got["a3"]["properties"] == {"tag": "A3"}


def test_a_value_of_another_kind_is_kept_and_told(w):
    _asset(w)
    w.dg.upload(w.ws, [("assets.csv", b"tag,label,price\nA1,Laptop,unknown\nA2,Desk,300\nA3,Lamp,cheap\n")])
    assert _all(w, "Asset")["a1"]["properties"]["price"] == "unknown" and _all(w, "Asset")["a2"]["properties"]["price"] == 300
    d = w.get("datasets")["items"][0]
    told = [q for q in w.get(f"datasets/{d['id']}")["dataset"]["quality"] if q["code"] == "NOT_AS_SAID"]
    assert [(q["column"], q["message"]) for q in told] == [
        ("price", "2 values are not numbers, which is what price was said to hold. The first is in row 1 of the table")]


def test_a_column_named_for_a_link_joins_the_records(w):
    asset = _asset(w)["id"]
    person = w.call("PUT", "ontology/types", {"name": "Employee", "key": "email", "properties": []})["id"]
    _link(w, asset, person, column="Owner")
    _link(w, asset, person, "checked by", column="checker")
    w.dg.upload(w.ws, [("assets.csv", b"tag,label,owner,checker\nA1,Laptop,ann@x.test,bob@x.test\nA2,Desk,bob@x.test,bob@x.test\n")])
    assert {n: lt["link_count"] for n, lt in _linked(w).items()} == {"held by": 2, "checked by": 2}
    assert _all(w, "Employee")["ann@x.test"]["properties"] == {"email": "ann@x.test"}
    assert "owner" not in _props(_types(w)["Asset"])
    # The next version of the file moves one of them.
    w.dg.upload(w.ws, [("assets.csv", b"tag,label,owner,checker\nA1,Laptop,ann@x.test,bob@x.test\nA2,Desk,ann@x.test,bob@x.test\n")])
    assert _linked(w)["held by"]["most_sources"] == 2 and _linked(w)["held by"]["link_count"] == 2


def test_a_link_within_one_type(w):
    person = w.call("PUT", "ontology/types", {"name": "Employee", "key": "email", "title": "called", "properties": [{"name": "called"}]})["id"]
    _link(w, person, person, "reports to", column="manager")
    w.dg.upload(w.ws, [("employees.csv", b"email,called,manager\nann@x.test,Ann,\nbob@x.test,Bob,ann@x.test\ncy@x.test,Cy,ann@x.test\n")])
    got = _all(w, "Employee")
    assert {k: v["title"] for k, v in got.items()} == {"ann@x.test": "Ann", "bob@x.test": "Bob", "cy@x.test": "Cy"}
    assert _linked(w)["reports to"]["link_count"] == 2 and _linked(w)["reports to"]["most_sources"] == 2


def test_links_that_cannot_be(w):
    a = _asset(w)["id"]
    _link(w, a, w.type_id)
    _link(w, a, w.type_id, "Held  By", 409)
    _link(w, a, "ot_none", status=404)
    _link(w, a, w.type_id, "x", 422, column="tag")
    _link(w, a, w.type_id, "y", column="Site")
    _link(w, a, w.type_id, "z", 409, column="site")


def test_a_property_is_added_to_a_type_from_a_file(w):
    at = f"ontology/types/{w.type_id}/properties"
    w.call("PUT", at, {"name": "vatNumber", "description": "As on the invoice"}, client=w.ed)
    w.call("PUT", at, {"name": "VATNUMBER"}, 409, w.ed)
    w.call("PUT", at, {"name": "vatNumber", "type": "integer"}, client=w.ed)
    assert _props(_types(w)["Customer"])["vatNumber"] == "integer"
    w.call("PUT", at, {"name": "vatNumber", "type": "text"}, client=w.ed)
    w.dg.upload(w.ws, [("customers.csv", b"customer_id,name,vat_number\nC1,Acme,12\nC2,Birch,13\nC3,Cedar,14\n")])
    assert w.props("C1")["vatNumber"] == "12"
    w.call("PUT", at, {"name": "vatNumber", "type": "integer"}, 409, w.ed)
    # The words of one that came from a file can change, and its kind goes on coming from files.
    w.call("PUT", at, {"name": "name", "description": "As registered"}, client=w.ed)
    p = next(p for p in _types(w)["Customer"]["properties"] if p["name"] == "name")
    assert p["description"] == "As registered" and "declared" not in p


def test_what_holds_nothing_can_be_deleted(w):
    a = _asset(w)["id"]
    lid = _link(w, a, w.type_id)["id"]
    w.call("PUT", "measures", {"kind": "metric", "name": "spent", "title": "Spent", "object_type_id": a, "aggregate": "sum", "property": "price"})
    r = w.ed.delete(f"/api/dg/workspaces/{w.ws}/ontology/types/{a}/properties/price", headers={"x-datagram-client": "web"})
    assert r.status_code == 409 and r.json()["detail"] == "The metric Spent uses price, so it stays"
    w.call("DELETE", f"ontology/types/{a}/properties/tag", status=409, client=w.ed)
    w.call("DELETE", f"ontology/types/{a}/properties/nothing", status=404, client=w.ed)
    w.call("DELETE", f"ontology/types/{a}/properties/room", client=w.ed)
    assert "room" not in _props(_types(w)["Asset"])
    w.call("DELETE", f"ontology/types/{a}", status=409, client=w.ed)
    w.call("DELETE", "measures/spent")
    w.call("PUT", "measures", {"kind": "rule", "name": "held", "title": "Held", "object_type_id": w.type_id, "conditions": [{"link_type_id": lid, "op": "gte", "value": 1}]})
    w.call("DELETE", f"ontology/links/{lid}", status=409, client=w.ed)
    w.call("DELETE", "measures/held")
    w.call("DELETE", f"ontology/links/{lid}", client=w.ed)
    w.call("DELETE", f"ontology/links/{lid}", status=404, client=w.ed)
    w.call("DELETE", f"ontology/types/{a}", client=w.ed)
    assert set(_types(w)) == {"Customer"} and w.get("ontology")["versions"][0]["change"]["op"] == "delete_object_type"
    _asset(w)


def test_what_holds_a_value_stays(w):
    w.call("DELETE", f"ontology/types/{w.type_id}", status=409, client=w.ed)
    prop = next(p["name"] for p in _types(w)["Customer"]["properties"] if p["name"] not in ("customerId", "name"))
    w.call("DELETE", f"ontology/types/{w.type_id}/properties/{prop}", status=409, client=w.ed)
    w.dg.upload(w.ws, [("orders.csv", b"order_id,customer_id\nO1,C1\n")])
    for lt in w.get("ontology")["link_types"]:
        w.call("DELETE", f"ontology/links/{lt['id']}", status=409, client=w.ed)


def test_a_limit_an_owner_set_is_not_undone_by_deleting(w):
    a = _asset(w)["id"]
    w.call("PUT", f"ontology/types/{a}/visibility", {"property": "price", "visible_to": "owner"})
    w.call("DELETE", f"ontology/types/{a}/properties/price", status=403, client=w.ed)
    w.call("PUT", f"ontology/types/{a}/properties", {"name": "price", "type": "text"}, 403, w.ed)
    w.call("DELETE", f"ontology/types/{a}", status=403, client=w.ed)
    w.call("DELETE", f"ontology/types/{a}")


def test_a_whole_model_in_a_draft(w):
    d = _start(w, "Assets")
    _in(w, d, "PUT", "ontology/types", ASSET)
    a = next(t["id"] for t in _in(w, d, "GET", "ontology")["object_types"] if t["name"] == "Asset")
    _in(w, d, "PUT", "ontology/links", {"name": "held by", "source_type_id": a, "target_type_id": w.type_id})
    _in(w, d, "PUT", f"ontology/types/{a}/properties", {"name": "weight", "type": "decimal"})
    _in(w, d, "DELETE", f"ontology/types/{a}/properties/room")
    assert set(_types(w)) == {"Customer"}
    shown = _show(w, d)
    assert [c["title"] for c in shown["changes"]] == ["Add object type Asset", "Add link held by", "Add property weight of Asset", "Delete property room of Asset"]
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    assert {"weight", "price"} <= set(_props(_types(w)["Asset"])) and "held by" in _linked(w)


def test_an_owner_approves_a_new_type(w):
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    assert _asset(w)["proposed"] and set(_types(w)) == {"Customer"}
    task, = [r for r in w.get("reviews")["items"] if r["kind"] == "definition"]
    assert task["title"] == "Add object type Asset" and ["Identified by", "", "tag"] in task["payload"]["rows"]
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert "Asset" in _types(w)


def test_records_are_made_by_an_action(w):
    a = _asset(w)["id"]
    w.call("PUT", "action-types", {"name": "buy", "title": "Buy", "starts_from": "nothing", "object_type_id": a, "requires_approval": False,
                                   "parameters": [{"name": "tag"}, {"name": "price", "type": "number"}],
                                   "edits": [{"op": "create_object", "object_type_id": a, "key": "tag", "values": [{"property": "price", "parameter": "price"}]}]})
    w.call("POST", "action-types/buy/runs", {"parameters": {"tag": "A9", "price": 12.5}})
    assert _all(w, "Asset")["a9"]["properties"] == {"tag": "A9", "price": 12.5}
    w.dg.upload(w.ws, [("assets.csv", b"tag,label\nA9,Chair\nA10,Table\n")])
    assert _all(w, "Asset")["a9"]["title"] == "Chair" and _all(w, "Asset")["a9"]["properties"]["price"] == 12.5
