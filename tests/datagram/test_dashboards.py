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
    assert w.get("dashboards")["items"] == [{"id": did, "name": "Money", "folder_id": None, "may_change": True}]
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


# --------------------------------------------------------------------------- pages, and tiles that follow a chosen record
def _app(w):
    cust = w.types["Customer"]["id"]
    return [{"kind": "list", "object_type_id": cust, "columns": ["city"], "opens": 1},
            {"kind": "record", "object_type_id": cust, "columns": ["city"], "page": 1},
            {**NUMBER, "page": 1, "follows": cust}, {**CHART, "page": 1, "follows": cust}, {**LIST, "page": 1, "follows": cust}]


def _of(w, title):
    rows = w.get(f"objects?type_id={w.types['Customer']['id']}")
    return json.dumps({w.types["Customer"]["id"]: next(o["id"] for o in rows["items"] if o["title"] == title)})


def test_a_page_about_one_chosen_record(w):
    did = _make(w, *_app(w), pages=["Customers", "One customer"], filters=["city"])["id"]
    first = _show(w, did)
    assert first["pages"] == ["Customers", "One customer"] and first["to_choose"] == [w.types["Customer"]["id"]] and first["chosen"] == []
    assert first["tiles"][0]["total"] == 2 and "result" not in first["tiles"][2], "only the open page is worked out"
    waiting = _show(w, did, page=1)["tiles"]
    assert [t.get("waits_for") for t in waiting] == [None, *["Customer"] * 4] and "result" not in waiting[2]
    d = _show(w, did, page=1, of=_of(w, "Bose"))
    _, one, due, split, listed = d["tiles"]
    assert d["chosen"][0]["title"] == "Bose" and [o["values"] for o in one["objects"]] == [["Goa"]]
    assert due["result"]["value"] == 75 and due["result"]["objects_used"] == 2
    assert {g["group"]: g["value"] for g in split["result"]["groups"]} == {"open": 75}
    assert [o["title"] for o in listed["objects"]] == ["I3", "I4"]
    both = _show(w, did, [{"property": "city", "value": "Pune"}], page=1, of=_of(w, "Bose"))["tiles"]
    assert both[1]["total"] == 1 and both[2]["result"]["value"] in (0, None), "a filter does not take away the chosen record itself"
    gone = _show(w, did, page=1, of=json.dumps({w.types["Customer"]["id"]: "obj_x"}))
    assert gone["chosen"] == [] and gone["tiles"][1]["waits_for"] == "Customer"
    wrong = json.dumps({w.types["Customer"]["id"]: w.get(f"objects?type_id={w.inv}")["items"][0]["id"]})
    assert _show(w, did, page=1, of=wrong)["chosen"] == [], "an object of another type is not a customer"
    w.call("GET", f"dashboards/{did}?of=[1]", None, 422)
    assert _show(w, did, page=5)["page"] == 0


def test_a_chosen_record_on_a_past_day(w):
    from datetime import timedelta

    from dragdata.datagram import db as T
    did = _make(w, *_app(w), pages=["Customers", "One customer"])["id"]
    today = T.now().date()
    d = _show(w, did, page=1, of=_of(w, "Asha"), on=today.isoformat())["tiles"]
    assert d[2]["result"]["value"] == 60 and [o["title"] for o in d[4]["objects"]] == ["I1"]
    before = _show(w, did, page=1, of=_of(w, "Asha"), on=(today - timedelta(days=3)).isoformat())["tiles"]
    assert "Nothing is known before" in before[2]["problem"]


def test_what_a_chosen_record_cannot_reach_is_refused(w):
    cust = w.types["Customer"]["id"]
    pick = {"kind": "list", "object_type_id": cust}
    assert "Add a list of Customer" in _make(w, {**NUMBER, "follows": cust}, status=422)["detail"]
    assert "has no link to Customer" in _make(w, pick, {"kind": "number", "measure": "net", "follows": cust}, status=422)["detail"], \
        "credit notes are part of it, and belong to no customer"
    _make(w, pick, {**NUMBER, "follows": "ot_nothing"}, status=404)
    for tiles, over in (([{**NOTE, "page": 1}], {}), ([{**NOTE, "follows": cust}], {}), ([{**pick, "opens": 2}], {"pages": ["A", "B"]}),
                        ([NOTE], {"pages": ["A", "a "]}), ([NOTE] * 17, {}), ([{**NUMBER, "link": "lt_x"}], {})):
        _make(w, *tiles, status=422, **over)


def test_a_hidden_property_stays_hidden_in_a_page_about_one_record(w):
    did = _make(w, *_app(w), pages=["Customers", "One customer"])["id"]
    w.call("PUT", f"ontology/types/{w.types['Customer']['id']}/visibility", {"property": "city", "visible_to": "owner"})
    view = w.member("v@example.com", "viewer")
    one = _show(w, did, client=view, page=1, of=_of(w, "Bose"))["tiles"][1]
    assert one["columns"] == [] and one["columns_left_out"] == 1 and "Goa" not in json.dumps(one)


def test_a_dashboard_without_pages_is_saved_as_before(w, dg):
    did = _make(w, NUMBER, LIST)["id"]
    from dragdata.datagram import db as T
    import sqlalchemy as sa
    with dg.rt.engine.connect() as conn:
        d = conn.execute(sa.select(T.dashboards.c.definition).where(T.dashboards.c.id == did)).scalar()
    assert "pages" not in d and not {"page", "follows", "link", "opens"} & {k for t in d["tiles"] for k in t}


def test_two_links_to_the_same_type_need_a_choice(w, dg):
    import sqlalchemy as sa

    from dragdata.datagram import db as T
    with dg.rt.engine.begin() as conn:
        old = dict(conn.execute(sa.select(T.link_types).where(T.link_types.c.workspace_id == w.ws)).mappings().one())
        conn.execute(T.link_types.insert().values({**old, "id": "lt_guarantor", "name": "guaranteed by"}))
        of = json.loads(_of(w, "Bose"))[old["target_type_id"]]
        link = dict(conn.execute(sa.select(T.links).where(T.links.c.link_type_id == old["id"], T.links.c.target_id != of).limit(1)).mappings().one())
        conn.execute(T.links.insert().values({**link, "id": "gl_guarantor", "link_type_id": "lt_guarantor", "target_id": of}))
    app = _app(w)
    pages = ["Customers", "One customer"]
    assert "several links" in _make(w, *app, pages=pages, status=422)["detail"]
    did = _make(w, *app[:2], *({**t, "link": "lt_guarantor"} for t in app[2:]), pages=pages)["id"]
    tiles = _show(w, did, page=1, of=_of(w, "Bose"))["tiles"]
    assert tiles[2]["result"]["objects_used"] == 1, "only the invoice that Bose guarantees"


def test_an_interface_follows_the_chosen_record_through_each_of_its_types(w):
    w.call("PUT", "ontology/interfaces", {"name": "Bill", "properties": [{"name": "total", "type": "decimal"}], "implementations": [
        {"object_type_id": w.inv, "properties": {"total": "amount"}},
        {"object_type_id": w.types["CreditNote"]["id"], "properties": {"total": "credit"}}]})
    bill = w.get("ontology")["interfaces"][0]["id"]
    app = _app(w)
    did = _make(w, *app[:2], {"kind": "list", "object_type_id": bill, "columns": ["total"], "page": 1, "follows": app[0]["object_type_id"]},
                pages=["Customers", "One customer"])["id"]
    listed = _show(w, did, page=1, of=_of(w, "Bose"))["tiles"][2]
    assert sorted(o["title"] for o in listed["objects"]) == ["I3", "I4"], "credit notes have no link to a customer, so none is shown"


def test_a_list_follows_a_record_two_links_away(w, dg):
    from dragdata.datagram import db as T
    dg.upload(w.ws, [("payments.csv", b"payment_id,invoice_id,received\nP1,I1,40\nP2,I3,20\nP3,I4,5\n")])
    o = w.get("ontology")
    pay = next(t for t in o["object_types"] if t["name"] == "Payment")["id"]
    cust = w.types["Customer"]["id"]
    link = {(k["source_type_id"], k["target_type_id"]): k["id"] for k in o["link_types"]}
    over = {"page": 1, "follows": cust, "link": link[pay, w.inv], "then": link[w.inv, cust]}
    w.call("PUT", "measures", {"kind": "metric", "name": "received", "title": "Received", "object_type_id": pay, "aggregate": "sum", "property": "received"})
    listed = {"kind": "list", "object_type_id": pay, "columns": ["received"], **over}
    pages = ["Customers", "One customer"]
    did = _make(w, *_app(w)[:2], listed, {"kind": "number", "measure": "received", **over}, pages=pages)["id"]
    for day in ({}, {"on": T.now().date().isoformat()}):
        tiles = _show(w, did, page=1, of=_of(w, "Bose"), **day)["tiles"]
        assert [x["title"] for x in tiles[2]["objects"]] == ["P2", "P3"] and tiles[3]["result"]["value"] == 25
    assert any(u["title"] == "Money" for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"]), "the type in between matters too"
    edges = {(e["from"], e["to"]) for e in w.get("flow")["edges"]}
    assert (w.inv, did) in edges
    for wrong, why in (({**listed, "link": None}, "in between"), ({**listed, "then": link[pay, w.inv]}, "no links that lead"),
                       ({**listed, "link": link[w.inv, cust]}, "no links that lead")):
        assert why in json.dumps(_make(w, *_app(w)[:2], wrong, pages=pages, status=422, name="Other")["detail"])


def _saved(w, name, query, **inputs):
    return w.call("PUT", "sql/saved", {"name": name, "query": query, "inputs": [{"name": n, "type": k} for n, k in inputs.items()]})["id"]


OF = ("SELECT i.invoiceId, i.balance FROM Invoice i JOIN Invoice_to_Customer l ON l.from_id = i._id "
      "WHERE l.to_id = :customer AND i.amount >= :least ORDER BY 1")


def test_a_saved_query_follows_the_chosen_record(w):
    cust, q = w.types["Customer"]["id"], _saved(w, "Of one customer", OF, customer="text", least="number")
    some = {"kind": "list", "object_type_id": cust}
    tile = {"kind": "query", "query": q, "follows": cust, "takes": "customer", "inputs": {"least": 150}}
    did = _make(w, some, tile, {"kind": "query", "query": _saved(w, "How many", "SELECT count(*) FROM Invoice")}, filters=["city"])["id"]
    lst, waits, many = _show(w, did)["tiles"]
    assert waits["waits_for"] == "Customer" and (many["asked"], many["answer"]["rows"]) == ("How many", [[4]])
    asha = next(o["id"] for o in lst["objects"] if o["title"] == "Asha")
    d = _show(w, did, [{"property": "city", "value": "Pune"}], of=json.dumps({cust: asha}))["tiles"]
    assert d[1]["answer"]["rows"] == [["I2", 0]] and d[1]["not_filtered_by"] == ["city"]
    assert "not on a past day" in _show(w, did, on="2020-01-01")["tiles"][2]["problem"]
    w.call("DELETE", f"sql/saved/{q}")
    d = _show(w, did, of=json.dumps({cust: asha}))["tiles"]
    assert "not there any more" in d[1]["problem"] and d[2]["answer"]["rows"] == [[4]]


def test_query_tiles_that_cannot_work_are_refused(w):
    cust, q = w.types["Customer"]["id"], _saved(w, "Of one customer", OF, customer="text", least="number")
    some, tile = {"kind": "list", "object_type_id": cust}, {"kind": "query", "query": q, "follows": cust, "takes": "customer", "inputs": {"least": 1}}
    for bad in ({**tile, "query": "sq_no"}, {**tile, "inputs": {}}, {**tile, "inputs": {"least": "x"}}, {**tile, "inputs": {"least": 1, "other": 1}}, {**tile, "takes": "least"},
                {**tile, "takes": None}, {**tile, "follows": None}, {**tile, "query": None}, {**tile, "measure": "due"}, {**NUMBER, "query": q}):
        _make(w, some, bad, status=404 if bad["query"] == "sq_no" else 422)
    _make(w, tile, status=422)  # nothing to choose from
    one = {"kind": "query", "query": _saved(w, "One", "SELECT 1")}
    _make(w, *[one] * 5, status=422)
    _make(w, *[one] * 4)


def test_a_query_tile_tells_nothing_hidden(w):
    v = w.member("v@example.com", "viewer")
    did = _make(w, {"kind": "query", "query": _saved(w, "Paid", "SELECT sum(paid) FROM Invoice")}, {"kind": "query", "query": _saved(w, "All", "SELECT * FROM Invoice")})["id"]
    assert _show(w, did, client=v)["tiles"][0]["answer"]["rows"] == [[240]]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "editor"})
    a, b = _show(w, did, client=v)["tiles"]
    assert (a["query"], a["inputs"], a["takes"]) == (None, {}, None) and b["query"]
    assert "may not see" in a["problem"] and "answer" not in a and not {"paid", "balance"} & set(b["answer"]["columns"])
    assert _show(w, did)["tiles"][0]["answer"]["rows"] == [[240]]
