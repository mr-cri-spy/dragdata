"""Links between records of files that name the same bill or party differently. All names and numbers are made up."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import valid_time as V

from .test_actions import Client
from .test_drafts import _in

BILLS = b"bill_no,party,amount\nSG/001,Asha Stores,118000\nSG/002,Bharat Kirana,30090\nSG/003,Asha Stores,14160\n"
DUES = b"due_no,pending\nSG/001,68000\nSG/002,30090\nADV-7,5000\n"
NAMES = ("name", "source_type_id", "target_type_id", "property")


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.ed = c.member("ed@example.test", "editor")
    return c


def up(w, *names, **other):
    for n, text in {**{n: {"bills": BILLS, "dues": DUES}[n] for n in names}, **other}.items():
        w.dg.upload(w.ws, [(f"{n}.csv", text)])


def types(w):
    return {t["name"]: t for t in w.get("ontology")["object_types"]}


def found(w):
    return {(s["source"], s["property"], s["target"]): s for s in w.get("ontology/links/suggestions", w.ed)["items"]}


def add(w, source="Due", prop="dueNo", target="Bill", status=200, client=None, **more):
    t = types(w)
    return w.call("PUT", "ontology/links", {"name": "is for", "source_type_id": t[source]["id"], "target_type_id": t[target]["id"], "property": prop, **more},
                  status, client or w.ed)


def joined(w, name="is for", status="active"):
    a, b, k = T.objects.alias("a"), T.objects.alias("b"), T.links.c
    with w.dg.rt.engine.connect() as conn:
        return {(x.a, x.b) for x in conn.execute(sa.select(a.c.key_value.label("a"), b.c.key_value.label("b")).select_from(
            T.links.join(T.link_types, T.link_types.c.id == k.link_type_id).join(a, a.c.id == k.source_id).join(b, b.c.id == k.target_id)).where(
            T.link_types.c.name == name, k.status == status))}


BOTH = {("sg/001", "sg/001"), ("sg/002", "sg/002")}


def test_what_the_values_say_is_found_and_accepted(w):
    up(w, "bills", "dues")
    (s,) = [s for (a, _, b), s in found(w).items() if {a, b} == {"Due", "Bill"}]
    assert (s["found"], s["looked_at"]) == (2, 3) and s["examples"] == ["SG/001", "SG/002"]
    done = w.call("PUT", "ontology/links", {k: s[k] for k in NAMES}, client=w.ed)
    assert done["linked"] == 2 and not found(w), "a key is told of from one side only, and not again once it is there"
    lt = next(x for x in w.get("ontology")["link_types"] if x["id"] == done["id"])
    assert lt["link_count"] == 2 and types(w)["Bill"]["object_count"] == 3, "no bill was made for the advance"


@pytest.mark.parametrize("order", [("bills", "dues"), ("dues", "bills")])
def test_whichever_file_comes_first(w, order):
    w.call("PUT", "ontology/types", {"name": "Bill", "key": "billNo", "properties": []}, client=w.ed)
    w.call("PUT", "ontology/types", {"name": "Due", "key": "dueNo", "properties": []}, client=w.ed)
    assert add(w)["linked"] == 0
    up(w, *order)
    assert joined(w) == BOTH
    assert {o["key"] for o in w.get("objects?size=50")["items"] if o["type"] == "Bill"} == {"sg/001", "sg/002", "sg/003"}


def test_files_that_change_and_go(w):
    up(w, "bills", "dues")
    add(w)
    up(w, dues=b"due_no,pending\nSG/002,1\nSG/003,2\n")
    assert joined(w) == {("sg/002", "sg/002"), ("sg/003", "sg/003")}
    up(w, bills=BILLS + b"SG/004,Chetan,9\n")
    up(w, dues=b"due_no,pending\nSG/002,1\nSG/003,2\nSG/004,3\n")
    assert len(joined(w)) == 3
    f = next(f for f in w.get("files")["items"] if f["filename"] == "dues.csv" and f["status"] not in ("SUPERSEDED", "DELETED"))
    w.call("DELETE", f"files/{f['id']}")
    assert not joined(w)
    up(w, "dues")
    assert joined(w) == BOTH


def test_a_property_that_is_no_key_stays_a_property(w):
    up(w, "bills", parties=b"name,city\nAsha Stores,Pune\nBharat Kirana,Satara\n")
    assert ("Bill", "party", "Party") in found(w)
    assert add(w, "Bill", "party", "Party")["linked"] == 3
    w.dg.upload(w.ws, [("more bills.csv", b"bill_no,party,amount\nSG/009,bharat  kirana,5\nSG/010,Dev,6\n")])
    bill = next(o for o in w.get("objects?size=50")["items"] if o["key"] == "sg/001")
    assert w.get(f"objects/{bill['id']}")["object"]["properties"]["party"] == "Asha Stores"
    w.call("POST", f"ontology/types/{types(w)['Bill']['id']}/rename-property", {"property": "party", "to": "customer"}, client=w.ed)
    up(w, bills=b"bill_no,party,amount\nSG/001,Bharat Kirana,118000\n")
    assert ("sg/001", "bharat kirana") in joined(w) and ("sg/001", "asha stores") not in joined(w), "a renamed property still leads there"


def test_small_numbers_do_not_count(w):
    up(w, rooms=b"room_id,floor\n1,1\n2,1\n3,2\n", visits=b"visit_code,guests\nV-1001,1\nV-1002,2\nV-1003,3\n")
    assert not [k for k in found(w) if k[1] == "guests"]


def test_what_cannot_be_linked(w):
    up(w, "bills", "dues")
    add(w, prop="nothing", status=404)
    add(w, prop="pending", column="x", status=422)
    add(w, "Bill", "billNo", "Bill", 422)
    add(w)
    add(w, name="again", status=409)
    viewer = w.member("vi@example.test", "viewer")
    add(w, "Bill", "party", "Due", 403, viewer)
    assert viewer.get(f"/api/dg/workspaces/{w.ws}/ontology/links/suggestions").status_code == 403


def test_a_link_does_not_show_what_is_hidden(w):
    up(w, "bills", parties=b"name,city\nAsha Stores,Pune\nBharat Kirana,Satara\n")
    bill = types(w)["Bill"]["id"]
    hide = {"property": "party", "visible_to": "owner"}
    w.call("PUT", f"ontology/types/{bill}/visibility", hide)
    assert not [k for k in found(w) if k[1] == "party"]
    add(w, "Bill", "party", "Party", 403)
    add(w, "Bill", "party", "Party", 409, w.c)
    w.call("PUT", f"ontology/types/{bill}/visibility", {**hide, "visible_to": "viewer"})
    done = add(w, "Bill", "party", "Party")
    assert "goes by this property" in w.c.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{bill}/visibility", json=hide, headers={"x-datagram-client": "web"}).text
    w.call("DELETE", f"ontology/links/{done['id']}", client=w.ed)
    assert not joined(w)
    w.call("PUT", f"ontology/types/{bill}/visibility", hide)


def test_one_that_a_person_cut_stays_cut_and_keeps_the_link(w):
    up(w, "bills", "dues")
    done = add(w)
    with w.dg.rt.engine.begin() as conn:
        lid = conn.execute(sa.select(T.links.c.id).where(T.links.c.link_type_id == done["id"]).limit(1)).scalar()
        conn.execute(T.links.update().where(T.links.c.id == lid).values(status="cut"))
    up(w, bills=BILLS + b"SG/004,Chetan,9\n")
    assert len(joined(w)) == 1 and len(joined(w, status="cut")) == 1
    w.call("DELETE", f"ontology/links/{done['id']}", status=409, client=w.ed)


def test_a_column_that_comes_to_mean_something_else(w):
    up(w, "bills", parties=b"name,city\nAsha Stores,Pune\nBharat Kirana,Satara\n", more=b"bill_no,party,agent\nSG/011,Asha Stores,Ravi\n")
    w.dg.upload(w.ws, [("old bills.csv", b"bill_no,party\nSG/020,Asha Stores\n")])
    add(w, "Bill", "party", "Party")
    assert ("sg/020", "asha stores") in joined(w)
    m = next(m for m in w.get("ontology")["mappings"] if m["source_column"] == "party" and m["dataset"].startswith("old"))
    w.call("PATCH", f"ontology/mappings/{m['id']}", {"property_name": "seller"}, client=w.ed)
    assert ("sg/020", "asha stores") not in joined(w) and len(joined(w)) == 4


def test_a_draft_shows_it_first(w):
    up(w, "bills", "dues")
    rid = w.call("POST", "drafts", {"name": "Link the dues"}, client=w.ed)["id"]
    t = types(w)
    _in(w, rid, "PUT", "ontology/links", {"name": "is for", "source_type_id": t["Due"]["id"], "target_type_id": t["Bill"]["id"], "property": "dueNo"})
    assert next(x for x in _in(w, rid, "GET", "ontology")["link_types"] if x["name"] == "is for")["link_count"] == 2
    assert not joined(w) and not _in(w, rid, "GET", "ontology/links/suggestions")["items"]
    assert w.call("POST", f"drafts/{rid}/finish", client=w.ed) == {"applied": True}
    assert joined(w) == BOTH


def test_a_merged_record_is_still_called_by_both_names(w):
    up(w, parties=b"name,city\nAsha Stores,Pune\nAsha Store,Pune\n")
    ids = {o["key"]: o["id"] for o in w.get("objects?size=50")["items"]}
    w.call("POST", f"objects/{ids['asha stores']}/merge", {"other_id": ids["asha store"]})
    w.call("PUT", "ontology/types", {"name": "Bill", "key": "billNo", "properties": [{"name": "party"}]}, client=w.ed)
    add(w, "Bill", "party", "Party")
    up(w, bills=b"bill_no,party\nSG/001,Asha Store\nSG/002,Asha Stores\n")
    assert joined(w) == {("sg/001", "asha stores"), ("sg/002", "asha stores")}


def test_a_type_that_a_label_closes(w):
    up(w, "bills", parties=b"name,city\nAsha Stores,Pune\nBharat Kirana,Satara\n")
    add(w, "Bill", "party", "Party")
    w.call("PUT", "labels", {"id": None, "name": "Partners", "kinds": [], "people": [], "types": [types(w)["Party"]["id"]]})
    bill = next(o for o in w.get("objects?size=50", w.ed)["items"] if o["key"] == "sg/001")
    assert "Asha" not in str(w.get(f"objects/{bill['id']}", w.ed)), "the value that names the closed record is closed too"
    up(w, bills=BILLS + b"SG/009,Asha Stores,1\n")
    assert ("sg/009", "asha stores") in joined(w), "and files go on being linked"


def _status(w, bill, party):
    return next((s for s in ("active", "cut", "removed") if (bill, party) in joined(w, status=s)), None)


@pytest.mark.parametrize("cut", [False, True])
def test_undoing_a_merge_leads_each_to_the_one_it_names(w, cut):
    up(w, parties=b"name,city\nAsha Stores,Pune\nAsha Store,Pune\n")
    ids = {o["key"]: o["id"] for o in w.get("objects?size=50")["items"]}
    merge = w.call("POST", f"objects/{ids['asha stores']}/merge", {"other_id": ids["asha store"]})["merge_id"]
    up(w, bills=b"bill_no,party\nSG/001,Asha Store\nSG/002,Asha Stores\nSG/003,Asha Store\n")
    add(w, "Bill", "party", "Party")
    bills = {o["key"]: o["id"] for o in w.get("objects?size=50")["items"] if o["type"] == "Bill"}
    with w.dg.rt.engine.begin() as conn:  # as a person who changes the value, and one who cuts the link, leave them
        conn.execute(T.assertions.update().where(T.assertions.c.object_id == bills["sg/003"], T.assertions.c.property == "party").values(active=False))
        if cut:
            conn.execute(T.links.update().where(T.links.c.source_id == bills["sg/001"]).values(status="cut"))
    w.call("POST", f"merges/{merge}/undo")
    assert _status(w, "sg/001", "asha store") == ("cut" if cut else "active")
    assert _status(w, "sg/001", "asha stores") == ("cut" if cut else "removed")
    assert _status(w, "sg/002", "asha stores") == "active" and _status(w, "sg/002", "asha store") is None
    assert _status(w, "sg/003", "asha store") == "active" and _status(w, "sg/003", "asha stores") == "removed"


def test_undoing_a_merge_brings_back_a_link_between_the_two(w):
    w.call("PUT", "ontology/types", {"name": "Worker", "key": "workerNo", "properties": [{"name": "boss"}]}, client=w.ed)
    add(w, "Worker", "boss", "Worker")
    up(w, workers=b"worker_no,boss\nW-1001,\nW-1002,W-1009\n")
    ids = {o["key"]: o["id"] for o in w.get("objects?size=50")["items"]}
    merge = w.call("POST", f"objects/{ids['w-1002']}/merge", {"other_id": ids["w-1001"]})["merge_id"]
    up(w, workers=b"worker_no,boss\nW-1001,\nW-1002,W-1001\n")
    assert not joined(w)
    w.call("POST", f"merges/{merge}/undo")
    assert joined(w) == {("w-1002", "w-1001")}


def test_a_column_of_one_file_leaves_the_links_of_others(w):
    up(w, "bills", parties=b"name,city\nAsha Stores,Pune\nBharat Kirana,Satara\n")
    w.dg.upload(w.ws, [("old bills.csv", b"bill_no,party\nSG/020,Asha Stores\n")])
    add(w, "Bill", "party", "Party")
    with w.dg.rt.engine.begin() as conn:  # as a person who changes the value of this bill leaves it
        bill = conn.execute(sa.select(T.objects.c.id).where(T.objects.c.key_value == "sg/001")).scalar_one()
        conn.execute(T.assertions.update().where(T.assertions.c.object_id == bill, T.assertions.c.property == "party").values(active=False))
    m = next(m for m in w.get("ontology")["mappings"] if m["source_column"] == "party" and m["dataset"].startswith("old"))
    w.call("PATCH", f"ontology/mappings/{m['id']}", {"property_name": "seller"}, client=w.ed)
    assert joined(w) == {("sg/001", "asha stores"), ("sg/002", "bharat kirana"), ("sg/003", "asha stores")}


def test_only_what_files_say_is_suggested(w):
    up(w, "bills", parties=b"name,city\nAsha Stores,Pune\nBharat Kirana,Satara\n")
    with w.dg.rt.engine.begin() as conn:  # as if somebody had typed each of them
        conn.execute(T.assertions.update().where(T.assertions.c.property == "party").values(file_id=None))
    assert ("Bill", "party", "Party") not in found(w)


def test_a_label_outlasts_the_link(w):
    up(w, "bills", parties=b"name,city\nAsha Stores,Pune\nBharat Kirana,Satara\n")
    done = add(w, "Bill", "party", "Party")
    w.call("PUT", "labels", {"id": None, "name": "Partners", "kinds": [], "people": [], "types": [types(w)["Party"]["id"]]})
    w.call("DELETE", f"ontology/links/{done['id']}")
    bill = next(o for o in w.get("objects?size=50", w.ed)["items"] if o["key"] == "sg/001")
    assert "Asha" not in str(w.get(f"objects/{bill['id']}", w.ed))
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.label_properties.c.property)).scalars().all() == ["party"], "an owner finds it there, and can take it off"


# --------------------------------------------------------------------------- by a value that is not the key
GST = ("27AAPFU0939F1ZV", "27AAPFU0939F1ZW", "27AAPFU0939F1ZX")  # made up
PARTIES = f"name,gstin,city\nAsha Stores,{GST[0]},Pune\nBharat Kirana,{GST[1]},Satara\nChetan Traders,{GST[2]},Pune\n".encode()
BUYS = f"invoice_no,supplier_gstin,amount\nINV-101,{GST[0]},10\nINV-102,{GST[1].lower()},20\nINV-103,{GST[0]},30\n".encode()
BUY = {("inv-101", "asha stores"), ("inv-102", "bharat kirana"), ("inv-103", "asha stores")}


@pytest.fixture
def g(w):
    up(w, parties=PARTIES, buys=BUYS)
    t = types(w)
    w.source = next(n for n, x in t.items() if x["key_property"] == "invoiceNo")
    w.goal = next(n for n, x in t.items() if x["key_property"] == "name")
    return w


def by_gstin(w, status=200, **more):
    return add(w, w.source, "supplierGstin", w.goal, status, **{"target_property": "gstin", **more})


def test_a_value_that_only_one_has_is_found_and_accepted(g):
    (s,) = found(g).values()
    assert (s["source"], s["property"], s["target"], s["target_property"], s["found"]) == (g.source, "supplierGstin", g.goal, "gstin", 2)
    done = g.call("PUT", "ontology/links", {k: s[k] for k in (*NAMES, "target_property")}, client=g.ed)
    assert done["linked"] == 3 and joined(g, s["name"]) == BUY and not found(g)
    assert next(x for x in g.get("ontology")["link_types"] if x["id"] == done["id"])["target_property"] == "gstin"


def test_cities_and_postcodes_are_no_such_value(w):
    up(w, parties=b"name,city,pincode\nAsha,Pune,411001\nBharat,Satara,415001\n", depots=b"depot_no,town,pin\nD-100,Pune,411001\nD-200,Satara,415001\n")
    assert not found(w)


def test_two_with_the_same_value_are_not_linked_until_merged(g):
    by_gstin(g)
    g.dg.upload(g.ws, [("more parties.csv", f"name,gstin,city\nAsha Store,{GST[0]},Pune\n".encode())])
    assert joined(g) == {("inv-102", "bharat kirana")}
    ids = {o["key"]: o["id"] for o in g.get("objects?size=50")["items"]}
    merge = g.call("POST", f"objects/{ids['asha stores']}/merge", {"other_id": ids["asha store"]})["merge_id"]
    assert joined(g) == BUY
    g.call("POST", f"merges/{merge}/undo")
    assert joined(g) == {("inv-102", "bharat kirana")}
    f = next(f for f in g.get("files")["items"] if f["filename"] == "more parties.csv")
    g.call("DELETE", f"files/{f['id']}")
    assert joined(g) == BUY


def test_it_follows_the_files_of_both_ends(g):
    by_gstin(g)
    up(g, parties=f"name,gstin,city\nAsha Stores,{GST[1]},Pune\nBharat Kirana,{GST[0]},Satara\n".encode())
    assert joined(g) == {("inv-101", "bharat kirana"), ("inv-102", "asha stores"), ("inv-103", "bharat kirana")}
    up(g, buys=f"invoice_no,supplier_gstin,amount\nINV-101,{GST[1]},10\n".encode())
    assert joined(g) == {("inv-101", "asha stores")}
    g.call("POST", f"ontology/types/{types(g)[g.goal]['id']}/rename-property", {"property": "gstin", "to": "taxNo"}, client=g.ed)
    up(g, parties=PARTIES, buys=BUYS)
    assert joined(g) == BUY, "a renamed property still leads there"


def test_a_value_that_a_person_changed_keeps_its_link(g):
    by_gstin(g)
    with g.dg.rt.engine.begin() as conn:
        party = conn.execute(sa.select(T.objects.c.id).where(T.objects.c.key_value == "bharat kirana")).scalar_one()
        conn.execute(T.assertions.update().where(T.assertions.c.object_id == party, T.assertions.c.property == "gstin").values(active=False))
    g.dg.upload(g.ws, [("more buys.csv", f"invoice_no,supplier_gstin,amount\nINV-104,{GST[2]},5\nINV-105,{GST[1]},5\n".encode())])
    assert joined(g) == BUY | {("inv-104", "chetan traders")}


def test_what_such_a_link_cannot_do(g):
    by_gstin(g, 404, target_property="nothing")
    by_gstin(g, 422, property=None)
    t = types(g)[g.goal]["id"]
    hide = {"property": "gstin", "visible_to": "owner"}
    g.call("PUT", f"ontology/types/{t}/visibility", hide)
    assert not found(g)
    by_gstin(g, 403)
    by_gstin(g, 409, client=g.c)
    g.call("PUT", f"ontology/types/{t}/visibility", {**hide, "visible_to": "viewer"})
    done = by_gstin(g)
    assert "leads to records by this property" in g.c.put(f"/api/dg/workspaces/{g.ws}/ontology/types/{t}/visibility", json=hide, headers={"x-datagram-client": "web"}).text
    g.call("DELETE", f"ontology/links/{done['id']}", client=g.ed)
    g.call("PUT", f"ontology/types/{t}/visibility", hide)
    with g.dg.rt.engine.connect() as conn:
        assert not conn.execute(sa.select(T.link_goals)).all()


def test_a_column_that_comes_to_be_something_else_at_the_other_end(g):
    by_gstin(g)
    g.dg.upload(g.ws, [("old parties.csv", b"name,gstin\nDev & Co,27AAPFU0939F1ZY\n"), ("old buys.csv", b"invoice_no,supplier_gstin\nINV-200,27AAPFU0939F1ZY\n")])
    assert ("inv-200", "dev & co") in joined(g)
    m = next(m for m in g.get("ontology")["mappings"] if m["source_column"] == "gstin" and m["dataset"].startswith("old"))
    g.call("PATCH", f"ontology/mappings/{m['id']}", {"property_name": "formerGstin"}, client=g.ed)
    assert joined(g) == BUY


def test_a_long_value_counts_as_a_whole(g):
    by_gstin(g)
    long = "a" * 300
    g.dg.upload(g.ws, [("more parties.csv", f"name,gstin,city\nDev,{long}1,Pune\nEla,{long}2,Pune\n".encode()),
                       ("more buys.csv", f"invoice_no,supplier_gstin,amount\nINV-201,{long}2,5\nINV-202,{long}3,5\n".encode())])
    assert joined(g) == BUY | {("inv-201", "ela")}


def test_a_property_with_a_long_name(w):
    name = "a" * 110
    up(w, parties=PARTIES.replace(b"gstin", name.encode()), buys=BUYS)
    (s,) = found(w).values()
    assert s["target_property"] == name
    w.call("PUT", "ontology/links", {k: s[k] for k in (*NAMES, "target_property")}, client=w.ed)
    assert joined(w, s["name"]) == BUY


def test_a_number_that_went_to_another_party(w, monkeypatch):
    """The first had it until 2021 and the second has it now, and next year a third one will."""
    monkeypatch.setattr(V, "today", lambda: "2026-12-22")
    up(w, buys=BUYS, parties=("party_id,gstin,valid_from,valid_to\nP-11,%s,2018-01-01,2021-12-31\nP-11,%s,2022-01-01,\n"
                              "P-12,%s,2022-01-01,2026-12-31\nP-13,%s,2027-01-01,\n" % (GST[0], GST[1], GST[0], GST[0])).encode())
    (s,) = found(w).values()
    assert s["target_property"] == "gstin" and s["found"] == 2
    w.call("PUT", "ontology/links", {k: s[k] for k in (*NAMES, "target_property")}, client=w.ed)
    assert joined(w, s["name"]) == {("inv-101", "p-12"), ("inv-102", "p-11"), ("inv-103", "p-12")}
    monkeypatch.setattr(V, "today", lambda: "2027-01-01")
    V.turn_the_page(w.dg.rt.engine)
    assert joined(w, s["name"]) == {("inv-101", "p-13"), ("inv-102", "p-11"), ("inv-103", "p-13")}


@pytest.mark.parametrize("how", ["file", "merge", "merge the other way"])
def test_a_link_of_a_changed_record_comes_back_once_the_value_is_one_partys_again(g, how):
    by_gstin(g)
    with g.dg.rt.engine.begin() as conn:  # as a person who changes the number on the invoice leaves it
        buy = conn.execute(sa.select(T.objects.c.id).where(T.objects.c.key_value == "inv-101")).scalar_one()
        conn.execute(T.assertions.update().where(T.assertions.c.object_id == buy, T.assertions.c.property == "supplierGstin").values(active=False))
    g.dg.upload(g.ws, [("more parties.csv", f"name,gstin,city\nAsha Store,{GST[0]},Pune\n".encode())])
    assert joined(g) == {("inv-102", "bharat kirana")}
    ids = {o["key"]: o["id"] for o in g.get("objects?size=50")["items"]}
    if how == "file":
        g.call("DELETE", f"files/{next(f['id'] for f in g.get('files')['items'] if f['filename'] == 'more parties.csv')}")
        assert joined(g) == BUY
        return
    one, other = ("asha stores", "asha store") if how == "merge" else ("asha store", "asha stores")
    g.call("POST", f"objects/{ids[one]}/merge", {"other_id": ids[other]})
    assert joined(g) == {("inv-101", one), ("inv-102", "bharat kirana"), ("inv-103", one)}


def test_a_link_that_was_never_there_does_not_come_from_a_changed_record(g):
    with g.dg.rt.engine.begin() as conn:
        buy = conn.execute(sa.select(T.objects.c.id).where(T.objects.c.key_value == "inv-101")).scalar_one()
        conn.execute(T.assertions.update().where(T.assertions.c.object_id == buy, T.assertions.c.property == "supplierGstin").values(active=False))
    by_gstin(g)
    assert joined(g) == BUY - {("inv-101", "asha stores")}


def test_what_was_cut_while_two_were_one_stays_cut(g):
    by_gstin(g)
    ids = {o["key"]: o["id"] for o in g.get("objects?size=50")["items"]}
    merge = g.call("POST", f"objects/{ids['chetan traders']}/merge", {"other_id": ids["asha stores"]})["merge_id"]
    g.dg.upload(g.ws, [("more buys.csv", f"invoice_no,supplier_gstin,amount\nINV-401,{GST[0]},5\nINV-402,{GST[0]},5\n".encode())])
    assert ("inv-401", "chetan traders") in joined(g)
    with g.dg.rt.engine.begin() as conn:
        buy = conn.execute(sa.select(T.objects.c.id).where(T.objects.c.key_value == "inv-401")).scalar_one()
        conn.execute(T.links.update().where(T.links.c.source_id == buy).values(status="cut"))
    g.call("POST", f"merges/{merge}/undo")
    assert joined(g) == BUY | {("inv-402", "asha stores")}
    assert _status(g, "inv-401", "asha stores") == "cut"
