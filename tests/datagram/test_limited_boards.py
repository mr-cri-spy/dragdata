"""Dashboards that an owner opens to people who see only some records."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest

from dragdata.datagram import db as T

from .test_row_limits import SECRETS, Limited


@pytest.fixture
def s(dg):
    s = Limited(dg)
    s.dg.upload(s.ws, [("bills.csv", b"bill_id,customer_id,amount,status\nB1,C1,100,open\nB2,C1,50,paid\nB3,C3,7000,open\n")])
    s.types = {t["name"]: t["id"] for t in s.get("ontology")["object_types"]}
    s.bill = s.types["Bill"]
    s.links = {lt["name"]: lt for lt in s.get("ontology")["link_types"]}

    def metric(name, tid, **over):
        s.call("PUT", "measures", {"kind": "metric", "name": name, "title": name.replace("_", " ").capitalize(), "object_type_id": tid, **over})
    metric("customers", s.type_id)
    metric("by_city", s.type_id, group_by="city")
    metric("billed", s.bill, aggregate="sum", property="amount")
    link = next(lt["id"] for lt in s.get("ontology")["link_types"] if {lt["source_type_id"], lt["target_type_id"]} == {s.type_id, s.bill})
    metric("without_a_bill", s.type_id, conditions=[{"link_type_id": link, "op": "is_empty"}])
    s.both = [s.pune, {"object_type_id": s.bill, "property": "status", "values": ["open"]}]

    def board(*tiles, shared=True, status=200, client=None, bid=None, **more):
        body = {"name": "Sales", "tiles": list(tiles), "for_limited": shared, **more}
        r = s.call("PUT" if bid else "POST", f"dashboards/{bid}" if bid else "dashboards", body, status, client)
        return r.get("id")
    s.make = board
    s.show = lambda bid, client=None, **q: s.get(f"dashboards/{bid}?" + "&".join(f"{k}={v if isinstance(v, (str, int)) else json.dumps(v)}" for k, v in q.items()),
                                                 client or s.member_client)
    return s


NOTE = {"kind": "note", "text": "Call them on Monday"}


def _number(name, **over):
    return {"kind": "number", "measure": name, **over}


def test_the_numbers_and_lists_are_over_their_own_records(s):
    s.see(s.both)
    bid = s.make(_number("customers"), {"kind": "chart", "measure": "by_city"}, NOTE, _number("billed", trend=True),
                 {"kind": "list", "object_type_id": s.type_id, "columns": ["city", "phone"], "sort": "city"}, filters=["city"])
    assert [b["name"] for b in s.get("dashboards", s.member_client)["items"]] == ["Sales"]
    d = s.show(bid)
    n, chart, note, billed, rows = d["tiles"]
    assert (n["result"]["value"], billed["result"]["value"], d["left_out"]) == (2, 7100, 0) and note["text"] == NOTE["text"]
    assert [g["group"] for g in chart["result"]["groups"]] == ["Pune"] and d["filters"] == [{"property": "city", "values": ["Pune"]}]
    assert {o["title"] for o in rows["objects"]} == s.titles(f"objects?type_id={s.type_id}&size=200") and rows["total"] == 2 and rows["of_type"] == "Customer"
    assert not billed["trend"] and not any(x in json.dumps(d) for x in SECRETS)
    assert s.show(bid, s.c)["tiles"][0]["result"]["value"] > 2
    assert s.show(bid, only=[{"property": "city", "value": "Delhi"}])["tiles"][0]["result"]["value"] == 0


def test_a_chosen_record_must_be_theirs(s):
    s.see(s.both)
    bid = s.make({"kind": "list", "object_type_id": s.type_id}, {"kind": "record", "object_type_id": s.type_id, "columns": ["city"]},
                 _number("billed", follows=s.type_id))
    mine, other = s.show(bid, of={s.type_id: s.ids["C1"]}), s.show(bid, of={s.type_id: s.ids["C3"]})
    assert mine["chosen"][0]["id"] == s.ids["C1"] and mine["tiles"][2]["result"]["value"] == 100  # the paid bill is not theirs
    assert other["chosen"] == [] and other["tiles"][1]["waits_for"] == "Customer" and other == s.show(bid, of={s.type_id: "obj_none"})
    assert s.show(bid, s.c, of={s.type_id: s.ids["C1"]})["tiles"][2]["result"]["value"] == 150


def test_what_needs_more_than_their_records_is_left_out(s):
    s.see([s.pune])
    s.call("PUT", "measures", {"kind": "metric", "name": "each", "title": "Billed to each", "object_type_id": s.type_id, "minus": ["billed"]})
    query = s.call("PUT", "sql/saved", {"name": "All of them", "query": "SELECT count(*) AS n FROM Customer"})["id"]
    s.call("PUT", f"ontology/types/{s.type_id}/formulas", {"name": "owes", "formula": "total(Bill, amount)"})
    bid = s.make(_number("without_a_bill"), {"kind": "query", "query": query, "title": "Asked"}, _number("billed"), {"kind": "list", "measure": "without_a_bill"},
                 {"kind": "list", "object_type_id": s.order}, {"kind": "list", "object_type_id": s.type_id, "columns": ["city", "owes"], "sort": "owes"}, NOTE, _number("each"))
    d = s.show(bid)
    assert [t["kind"] for t in d["tiles"]] == ["list", "note"] and d["left_out"] == 6
    assert d["tiles"][0]["columns"] == ["city"] and d["tiles"][0]["columns_left_out"] == 1
    assert not any(x in json.dumps(d) for x in ("illed", "Asked", "ithout", s.bill, s.order))
    assert len(s.show(bid, s.c)["tiles"]) == 8
    asked = s.show(bid, only=[{"property": "owes", "value": 7000}])  # it would tell of the others' bills
    assert [t["kind"] for t in asked["tiles"]] == ["note"] and asked["left_out"] == 7


def test_only_an_owner_opens_one_and_changes_it_then(s):
    editor = s.member("editor@example.com", "editor")
    s.make(NOTE, status=403, client=editor)
    bid = s.make(NOTE, shared=False, client=editor)
    s.see([s.pune])
    assert s.get("dashboards", s.member_client)["items"] == []
    s.call("GET", f"dashboards/{bid}", status=404, client=s.member_client)
    s.make(NOTE, bid=bid, version=1)
    s.show(bid)
    for shared in (True, False):
        s.make({**NOTE, "text": "Bharat Foods left"}, bid=bid, version=2, shared=shared, client=editor, status=403)
    s.call("DELETE", f"dashboards/{bid}", status=403, client=editor)
    s.call("GET", f"dashboards/{bid}?on=2026-01-01", status=403, client=s.member_client)
    s.make(NOTE, bid=bid, version=2, shared=False)
    s.call("GET", f"dashboards/{bid}", status=404, client=s.member_client)


def test_a_tile_on_another_page_is_not_named_before_it_was_tried(s):
    s.see([s.pune])
    bid = s.make(NOTE, _number("without_a_bill", page=1), {"kind": "list", "object_type_id": s.type_id, "page": 1}, pages=["First", "Second"])
    first, second = s.show(bid), s.show(bid, page=1)
    assert [t["kind"] for t in first["tiles"]] == ["note"] and first["left_out"] == 0
    assert [t["kind"] for t in second["tiles"]] == ["list"] and second["left_out"] == 1


def test_a_label_on_a_kind_of_record_leaves_its_tiles_out(s):
    viewer = s.member("viewer@example.com", "viewer")
    bid = s.make(_number("customers"), _number("billed"), {"kind": "list", "object_type_id": s.bill, "columns": ["amount", "status"]})
    assert len(s.show(bid, viewer)["tiles"]) == 3
    s.call("PUT", "labels", {"id": None, "name": "Clients", "types": [s.type_id], "people": []})
    d = s.show(bid, viewer)
    assert [t["measure"] for t in d["tiles"]] == ["billed", None] and d["left_out"] == 1 and "ustomer" not in json.dumps(d["tiles"][0])
    assert d["tiles"][1]["columns"] == ["amount", "status"] and d["tiles"][0]["result"]["value"] == 7150


def test_naming_today_shows_no_more_than_leaving_it_out(s):
    s.see(s.both)
    bid = s.make(_number("customers"), _number("billed"), {"kind": "list", "object_type_id": s.type_id})
    today = T.now().date()
    assert s.show(bid, on=str(today)) == s.show(bid)
    for other in (today - timedelta(days=1), today + timedelta(days=1)):
        assert "today only" in s.call("GET", f"dashboards/{bid}?on={other}", status=403, client=s.member_client)["detail"]


def test_a_tile_that_waits_for_a_record_is_left_out_too_if_it_reaches_beyond_theirs(s):
    s.see(s.both)
    link = next(lt["id"] for lt in s.links.values() if {lt["source_type_id"], lt["target_type_id"]} == {s.type_id, s.bill})
    s.call("PUT", "measures", {"kind": "metric", "name": "odd_bills", "title": "Bills of nobody", "object_type_id": s.bill,
                               "conditions": [{"link_type_id": link, "op": "is_empty"}]})
    bid = s.make({"kind": "list", "object_type_id": s.type_id, "columns": ["city"]}, _number("odd_bills", follows=s.type_id), _number("billed", follows=s.type_id))
    d = s.show(bid)
    assert d["left_out"] == 1 and "nobody" not in json.dumps(d) and [t["measure"] for t in d["tiles"]] == [None, "billed"]
    assert d["tiles"][1]["waits_for"] == "Customer"
