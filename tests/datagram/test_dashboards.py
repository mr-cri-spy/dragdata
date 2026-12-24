"""Dashboards: each reader's own numbers, filters that say what they cannot narrow, and definitions that are checked."""
from __future__ import annotations

import json

import pytest

from .test_actions import Client


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [
        ("customers.csv", b"customer_id,name,city\nC1,Asha,Pune\nC2,Bose,Goa\n"),
        ("invoices.csv", b"invoice_id,customer_id,amount,paid,city,status\nI1,C1,100,40,Pune,open\nI2,C1,200,200,Pune,paid\n"
                         b"I3,C2,70,,Goa,open\nI4,C2,5,0,,open\n"),
        ("credit_notes.csv", b"credit_note_id,credit,reason\nCN1,30,damaged\n")])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    c.inv = c.types["Invoice"]["id"]
    c.call("PUT", f"ontology/types/{c.inv}/formulas", {"name": "balance", "formula": "amount - first(paid, 0)"})

    def metric(name, title, **over):
        c.call("PUT", "measures", {"kind": "metric", "name": name, "title": title, "object_type_id": c.inv, **over})
    metric("due", "Still to pay", aggregate="sum", property="balance")
    metric("returned", "Credit notes", aggregate="sum", property="credit", object_type_id=c.types["CreditNote"]["id"])
    metric("net", "Net billed", aggregate="sum", property="amount", minus=["returned"])
    metric("by_status", "By status", aggregate="sum", property="amount", group_by="status")
    metric("open_ones", "Open invoices", kind="rule", conditions=[{"property": "status", "op": "eq", "value": "open"}])
    return c


NUMBER = {"kind": "number", "measure": "due", "trend": True}
CHART = {"kind": "chart", "measure": "by_status", "width": 2}
LIST = {"kind": "list", "measure": "open_ones", "columns": ["amount", "balance"], "sort": "balance", "descending": True, "width": 3}
NOTE = {"kind": "note", "text": "Call the biggest first"}


def _make(w, *tiles, status=200, name="Money", **over):
    return w.call("POST", "dashboards", {"name": name, "tiles": list(tiles), **over}, status)


def _show(w, did, only=(), client=None, **q):
    more = "".join(f"&{k}={v}" for k, v in q.items())
    return w.get(f"dashboards/{did}?only={json.dumps(list(only))}{more}", client)


def test_every_kind_of_tile(w):
    did = _make(w, NUMBER, CHART, LIST, NOTE, {"kind": "list", "object_type_id": w.types["Customer"]["id"], "columns": ["city"], "sort": "name", "rows": 1})["id"]
    assert w.get("dashboards")["items"] == [{"id": did, "name": "Money"}]
    n, c, x, note, all_of = _show(w, did)["tiles"]
    assert n["result"]["value"] == 135 and n["about"]["title"] == "Still to pay"
    assert {g["group"]: g["value"] for g in c["result"]["groups"]} == {"open": 175, "paid": 200}
    assert [(o["title"], o["values"]) for o in x["objects"]] == [("I3", [70, 70]), ("I1", [100, 60]), ("I4", [5, 5])]
    assert note["text"] == NOTE["text"] and (all_of["total"], [o["title"] for o in all_of["objects"]]) == (2, ["Asha"])


def test_a_filter_narrows_every_tile_it_fits_and_names_the_others(w):
    did = _make(w, NUMBER, CHART, LIST, {"kind": "number", "measure": "net"}, {"kind": "number", "measure": "returned"}, filters=["city"])["id"]
    d = _show(w, did, [{"property": "city", "value": "pune"}])
    assert d["filters"] == [{"property": "city", "values": ["Pune", "Goa"]}]
    n, c, x, net, back = d["tiles"]
    assert n["result"]["value"] == 60 and x["total"] == 1 and c["result"]["value"] == 300 and n["not_filtered_by"] == []
    assert net["result"]["value"] == 345 and net["not_filtered_by"] == ["city"], "a part that has no city keeps the whole unfiltered"
    assert back["result"]["value"] == 30 and back["not_filtered_by"] == ["city"]
    empty = _show(w, did, [{"property": "city", "value": None}])["tiles"]
    assert empty[0]["result"]["value"] == 5
    both = _show(w, did, [{"property": "city", "value": "Goa"}, {"property": "status", "value": "open"}])["tiles"]
    assert both[0]["result"]["value"] == 70
    w.call("GET", f"dashboards/{did}?only=[1]", None, 422)


def test_a_filter_reaches_the_parts_of_a_metric(w):
    w.call("PUT", "measures", {"kind": "metric", "name": "billed", "title": "Billed", "object_type_id": w.inv, "aggregate": "sum", "property": "amount"})
    w.call("PUT", "measures", {"kind": "metric", "name": "share", "title": "Share", "object_type_id": w.inv, "aggregate": "sum", "property": "balance", "over": "billed"})
    did = _make(w, {"kind": "number", "measure": "share"})["id"]
    [t] = _show(w, did, [{"property": "city", "value": "Pune"}])["tiles"]
    assert t["result"]["value"] == 0.2
    from dragdata.datagram import db as T
    [t] = _show(w, did, [{"property": "city", "value": "Pune"}], on=T.now().date())["tiles"]
    assert t["result"]["value"] == 0.2
    [t] = _show(w, did, on="2020-01-01")["tiles"]
    assert "Nothing is known before" in t["problem"]


@pytest.mark.parametrize("tile, why", [
    ({"kind": "number", "measure": "nope"}, "no metric or rule"), ({"kind": "chart", "measure": "due"}, "one number"),
    ({**LIST, "columns": ["wage"]}, "not a property"), ({**LIST, "action": "nope"}, "does not exist"),
    ({"kind": "list"}, "objects of one type"), ({"kind": "note", "text": " "}, "write something"), ({"kind": "number"}, "choose a metric"),
    ({**CHART, "trend": True}, "how it moved")])
def test_a_tile_that_cannot_work_is_refused(w, tile, why):
    r = w.dg.client.post(f"/api/dg/workspaces/{w.ws}/dashboards", json={"name": "x", "tiles": [tile]}, headers={"x-datagram-client": "web"})
    assert r.status_code in (404, 422) and why in r.text


def test_editing_and_deleting(w):
    did = _make(w, NUMBER)["id"]
    assert "already a dashboard" in _make(w, NOTE, name="MONEY", status=409)["detail"]
    assert "No tile" in _make(w, NOTE, name="Other", filters=["city"], status=422)["detail"]
    w.call("PUT", f"dashboards/{did}", {"name": "Cash", "tiles": [NOTE], "version": 1})
    assert "Someone else" in w.call("PUT", f"dashboards/{did}", {"name": "Cash", "tiles": [], "version": 1}, 409)["detail"]
    viewer = w.member("v@example.com", "viewer")
    assert _show(w, did, client=viewer)["name"] == "Cash"
    w.call("DELETE", f"dashboards/{did}", None, 403, viewer)
    w.call("DELETE", f"dashboards/{did}", None)
    assert w.get("dashboards")["items"] == []


def test_a_reader_gets_nothing_that_is_hidden_from_them(w):
    did = _make(w, NUMBER, LIST, {"kind": "list", "object_type_id": w.inv, "columns": ["amount"], "sort": "paid"}, filters=["paid"])["id"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "editor"})
    viewer = w.member("v@example.com", "viewer")
    d = _show(w, did, client=viewer)
    n, x, z = d["tiles"]
    assert d["filters"] == [{"property": "paid", "values": []}] and "hidden" in n["problem"] and "result" not in n
    assert x["columns"] == ["amount"] and x["columns_left_out"] == 1 and [o["title"] for o in x["objects"]] == ["I1", "I3", "I4"]
    assert [o["title"] for o in z["objects"]] == ["I1", "I2", "I3", "I4"], "the order says nothing about paid either"
    for only in ("paid", "balance"):
        assert all("hidden" in t["problem"] for t in _show(w, did, [{"property": only, "value": 40}], viewer)["tiles"])


def test_a_rename_and_a_deleted_metric(w):
    did = _make(w, {**LIST, "columns": ["amount", "city"], "sort": "city"}, NUMBER, {"kind": "list", "object_type_id": w.types["Customer"]["id"]}, filters=["city"])["id"]
    used = w.get(f"ontology/types/{w.inv}/usage")["used_by"]
    assert any(u["kind"] == "dashboard" and {"property": "city", "how": "shows it"} in u["reads"] for u in used)
    done = w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "city", "to": "town"})
    assert "Money" in done["updated"]
    d = _show(w, did)
    assert d["tiles"][0]["columns"] == ["amount", "town"] and [f["property"] for f in d["filters"]] == ["city", "town"]
    w.call("DELETE", "measures/due", None)
    d = _show(w, did)
    assert "any more" in d["tiles"][1]["problem"] and d["tiles"][0]["total"] == 3


def test_a_file_that_takes_the_name_of_a_formula_does_not_change_a_column(w, dg):
    did = _make(w, LIST, filters=["balance"])["id"]
    dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,balance,status\nI9,C1,5,1,open\n")])
    d = _show(w, did)
    assert d["tiles"][0]["columns"] == ["amount"] and d["tiles"][0]["columns_left_out"] == 1 and d["filters"][0]["values"] == []
    w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "balance", "to": "ledgerBalance"})
    assert _show(w, did)["tiles"][0]["columns"] == ["amount", "balance"]
