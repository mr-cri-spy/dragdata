"""Links that the types of an interface share, so one metric, rule or action can follow all of them."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa
from rdflib import OWL, RDF, RDFS

from dragdata.datagram import db as T
from dragdata.datagram import explore as E
from dragdata.datagram import impact
from dragdata.datagram.semantic_export import DG, ontology_rdf, workspace_ns

from .test_actions import Client, _mcp
from .test_interfaces import CUSTOMERS, SUPPLIERS

INVOICES = b"invoice_id,customer_id,amount,status\nI1,C1,100,open\nI2,C1,200,paid\nI3,C2,300,open\n"
BILLS = b"bill_id,supplier_id,amount,status\nB1,S1,50,open\nB2,S1,60,open\nB3,S1,70,open\n"


@pytest.fixture
def w(dg):
    c = Client.__new__(Client)
    c.dg, c.c, c.ws = dg, dg.client, dg.workspace()
    dg.upload(c.ws, [("customers.csv", CUSTOMERS), ("suppliers.csv", SUPPLIERS)])
    dg.upload(c.ws, [("invoices.csv", INVOICES), ("bills.csv", BILLS)])
    onto = c.get("ontology")
    c.types = {t["name"]: t["id"] for t in onto["object_types"]}
    c.ids = {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    c.links = {}
    for near, far in (("Customer", "Invoice"), ("Supplier", "Bill")):
        lt = next(x for x in onto["link_types"] if {x["source_type_id"], x["target_type_id"]} == {c.types[near], c.types[far]})
        c.links[near] = {"link_type_id": lt["id"], "direction": "out" if lt["source_type_id"] == c.types[near] else "in"}
    c.maps = {i["object_type_id"]: i["properties"] for i in c.get("ontology/interfaces/suggestion")["suggestion"]["implementations"]}
    c.party = _interface(c)["id"]
    return c


def _interface(w, status=200, own=None, drop=(), **over):
    """``own``: the link of each type. ``drop``: parts that the request does not send at all."""
    own = w.links if own is None else own
    body = {"name": "Party", "properties": [{"name": "name", "required": True}, {"name": "phone"}, {"name": "city"}],
            "links": [{"name": "documents"}], "implementations": [
                {"object_type_id": w.types[n], "properties": w.maps[w.types[n]], "links": {"documents": own[n]} if n in own else {}}
                for n in ("Customer", "Supplier")], **over}
    return w.call("PUT", "ontology/interfaces", {k: v for k, v in body.items() if k not in drop}, status)


def _metric(w, status=200, name="busy", **over):
    return w.call("PUT", "measures", {
        "kind": "metric", "name": name, "title": "Busy parties", "object_type_id": w.party,
        "conditions": [{"link_type_id": "documents", "op": "gte", "value": 2}], **over}, status)


def _action(w, status=200, edit=None, **over):
    return w.call("PUT", "action-types", {
        "name": "stop", "title": "Stop documents", "object_type_id": w.party, "requires_approval": False,
        "edits": [{"op": "set_linked", "link_type_id": "documents", "property": "status", "value": "on hold",
                   "only_if": {"property": "status", "op": "eq", "value": "open"}, **(edit or {})}], **over}, status)


def _run(w, key, status=200, client=None):
    return w.call("POST", "action-types/stop/runs", {"object_id": w.ids[key], "parameters": {}}, status, client)


def _statuses(w):
    return {k: w.props(k)["status"] for k in ("I1", "I2", "I3", "B1", "B2", "B3")}


OPEN = {"I1": "open", "I2": "paid", "I3": "open", "B1": "open", "B2": "open", "B3": "open"}


# --------------------------------------------------------------------------- the definition
def test_every_type_must_say_which_link_is_the_shared_one(w):
    assert "does not say which link is its documents" in _interface(w, 422, {"Customer": w.links["Customer"]})["detail"]
    # The supplier's link does not touch a customer, and the customer's runs one way only.
    assert "no longer has the link" in _interface(w, 422, {**w.links, "Customer": w.links["Supplier"]})["detail"]
    way = w.links["Customer"]
    back = {**way, "direction": "in" if way["direction"] == "out" else "out"}
    assert "no longer has the link" in _interface(w, 422, {**w.links, "Customer": back})["detail"]


def test_the_definition_is_kept_as_before_when_it_names_no_link(w):
    _interface(w, name="Plain", own={}, links=[])
    with w.dg.rt.engine.connect() as conn:
        d = conn.execute(sa.select(T.interfaces.c.definition).where(T.interfaces.c.name == "Plain")).scalar_one()
    assert "links" not in d and all("links" not in i for i in d["implementations"])


def test_a_page_from_before_the_update_cannot_drop_the_links_by_accident(w):
    assert "Reload the page" in _interface(w, 409, own={}, drop=("links",))["detail"]


def test_an_interface_that_extends_it_has_the_link_too(w):
    party = {"name": "Party", "properties": [{"name": "name", "required": True}], "links": [{"name": "documents"}]}
    names = {n: {"name": w.maps[w.types[n]]["name"]} for n in w.links}
    cover = {n: {"object_type_id": w.types[n], "properties": names[n], "links": {"documents": w.links[n]}} for n in w.links}
    w.call("PUT", "ontology/interfaces", {**party, "implementations": [cover["Supplier"]]})
    w.call("PUT", "ontology/interfaces", {"name": "Buyer", "extends": [w.party], "properties": [], "links": [],
                                          "implementations": [cover["Customer"]]})
    shapes = {i["name"]: i for i in w.get("ontology")["interfaces"]}
    assert shapes["Buyer"]["links"] == [{"name": "documents", "source": "Party"}] and shapes["Buyer"]["problem"] is None
    assert {i["object_type_id"]: i["links"]["documents"] for i in shapes["Party"]["implementations"]} == {
        w.types[n]: w.links[n] for n in w.links}
    _metric(w)
    assert w.get("measures/busy")["result"]["value"] == 2  # Party also counts the customers that only Buyer lists
    assert "already comes from Party" in w.call("PUT", "ontology/interfaces", {
        "name": "Buyer", "extends": [w.party], "properties": [], "links": [{"name": "Documents"}],
        "implementations": [{**cover["Customer"], "links": {"documents": w.links["Customer"], "Documents": w.links["Customer"]}}]},
        422)["detail"]


def test_a_link_in_use_cannot_be_taken_off(w):
    _metric(w)
    assert "uses the link documents" in _interface(w, 409, own={}, links=[])["detail"]
    w.call("DELETE", "measures/busy")
    _action(w)
    assert "uses the link documents" in _interface(w, 409, own={}, links=[])["detail"]


def _rule(w, status=200, own=None, **rule):
    """Party, with rules for its shared link."""
    return _interface(w, status, own, links=[{"name": "documents", **rule}])


def _limit(w, near, on, status=200):
    side = "one_target" if w.links[near]["direction"] == "out" else "one_source"
    return w.call("PUT", f"ontology/links/{w.links[near]['link_type_id']}/limit", {side: on}, status)


def _shape(w, name="Party"):
    return next(i for i in w.get("ontology")["interfaces"] if i["name"] == name)


def test_a_shared_link_can_be_left_out_by_a_type_when_not_required(w):
    only = {"Customer": w.links["Customer"]}
    _rule(w, own=only, required=False)
    assert _shape(w)["problem"] is None
    _metric(w)
    assert [o["id"] for o in w.get("measures/busy")["result"]["objects"]] == [w.ids["C1"]]
    _metric(w, name="idle", conditions=[{"link_type_id": "documents", "op": "is_empty"}])
    assert {o["id"] for o in w.get("measures/idle")["result"]["objects"]} == {w.ids["S1"], w.ids["S2"]}
    _action(w)
    a = w.get("action-types")["items"][0]
    assert a["applies_to_names"] == ["Customer"] and "Supplier has no documents" in a["left_out"][0]
    assert "cannot be used here" in _run(w, "S1", 422)["detail"]
    party = next(i for i in _mcp(w)("datagram_ontology")[0]["interfaces"] if i["name"] == "Party")
    assert set(party["links"]["documents"]) == {"Customer"} and party["link_rules"] == {"documents": "not every type has it"}
    with w.dg.rt.engine.connect() as conn:
        assert len(list(ontology_rdf(conn, w.ws).subjects(RDFS.subPropertyOf, workspace_ns(w.ws)["interface.Party.documents.link"]))) == 1
    assert "does not say which link" in _rule(w, 422, own=only, required=True)["detail"]
    assert "No object type has the link 'documents'" in _rule(w, 422, own={}, required=False)["detail"]


def test_a_shared_link_can_say_where_it_leads(w):
    assert "must lead to Invoice, but the one of Supplier leads to Bill" in _rule(w, 422, to=w.types["Invoice"])["detail"]
    assert "no longer in the ontology" in _rule(w, 422, to="if_nothing")["detail"]
    document = {"name": "Document", "properties": [{"name": "amount", "type": "integer"}], "links": []}
    cover = [{"object_type_id": w.types[n], "properties": {"amount": "amount"}} for n in ("Invoice", "Bill")]
    iid = w.call("PUT", "ontology/interfaces", {**document, "implementations": cover})["id"]
    _rule(w, to=iid)
    assert _shape(w)["links"] == [{"name": "documents", "to": iid}]
    # Document may not lose bills, or go, while Party leads to it.
    assert "Party would stop working" in w.call("PUT", "ontology/interfaces", {**document, "implementations": cover[:1]}, 409)["detail"]
    assert "Party would stop working" in w.call("DELETE", "ontology/interfaces/Document", status=409)["detail"]
    with w.dg.rt.engine.connect() as conn:
        g, ns = ontology_rdf(conn, w.ws), workspace_ns(w.ws)
    assert (ns["interface.Party.documents.link"], RDFS.range, ns["interface.Document"]) in g
    assert "does not mention them" in _rule(w, 409)["detail"]  # a page from before the rules cannot erase them
    _rule(w, to=None)
    w.call("DELETE", "ontology/interfaces/Document")


def test_a_shared_link_can_say_at_most_one(w):
    assert "choose one Invoice for each Customer" in _rule(w, 422, one=True)["detail"]
    _limit(w, "Customer", True)
    assert "choose one Bill for each Supplier" in _rule(w, 422, one=True)["detail"]
    _limit(w, "Supplier", True)
    _rule(w, one=True)
    assert _shape(w)["links"] == [{"name": "documents", "one": True}]
    assert "Party says that each object has only one" in _limit(w, "Supplier", False, 409)["detail"]
    with w.dg.rt.engine.connect() as conn:
        g, link = ontology_rdf(conn, w.ws), workspace_ns(w.ws)["interface.Party.documents.link"]
    # A reasoner would take two links as proof that both records are one, so this is a note and not an axiom.
    assert (link, RDF.type, OWL.FunctionalProperty) not in g
    assert g.value(link, DG.atMostOne).toPython() is True and g.value(link, DG.everyTypeHasIt).toPython() is True
    with w.dg.rt.engine.begin() as conn:  # another problem does not let the limit go
        i = T.interfaces
        d = conn.execute(sa.select(i.c.definition).where(i.c.id == w.party)).scalar_one()
        conn.execute(i.update().where(i.c.id == w.party).values(definition={**d, "implementations": [
            {**x, "properties": {**x["properties"], "phone": "gone"}} for x in d["implementations"]]}))
    assert "has no property gone" in _shape(w)["problem"]
    assert "Party says that each object has only one" in _limit(w, "Supplier", False, 409)["detail"]
    _rule(w, one=False)
    _limit(w, "Supplier", False)


def test_an_optional_link_that_no_type_has_counts_as_none(w):
    """Partner covers suppliers only, and gets the link from Buyer, which covers customers only."""
    buyer = w.call("PUT", "ontology/interfaces", {
        "name": "Buyer", "properties": [{"name": "name"}], "links": [{"name": "orders", "required": False}],
        "implementations": [{"object_type_id": w.types["Customer"], "properties": {"name": w.maps[w.types["Customer"]]["name"]},
                             "links": {"orders": w.links["Customer"]}}]})["id"]
    s = w.types["Supplier"]
    child = w.call("PUT", "ontology/interfaces", {"name": "Partner", "properties": [], "extends": [buyer],
                                                  "implementations": [{"object_type_id": s, "properties": {"name": w.maps[s]["name"]}}]})["id"]
    _metric(w, name="quiet", object_type_id=child, conditions=[{"link_type_id": "orders", "op": "eq", "value": 0}])
    assert w.ids["S1"] in {o["id"] for o in w.get("measures/quiet")["result"]["objects"]}


def test_an_interface_that_extends_two_keeps_the_stricter_rule(w):
    one = {"properties": [], "implementations": [{"object_type_id": w.types["Customer"], "properties": {},
                                                  "links": {"documents": w.links["Customer"]}}]}
    base = {**one, "properties": [{"name": "name"}], "implementations": [
        {**one["implementations"][0], "properties": {"name": w.maps[w.types["Customer"]]["name"]}}]}
    _limit(w, "Customer", True)
    a = w.call("PUT", "ontology/interfaces", {"name": "Loose", **base, "links": [{"name": "documents", "required": False}]})["id"]
    b = w.call("PUT", "ontology/interfaces", {"name": "Strict", **base, "links": [{"name": "documents", "one": True, "to": w.types["Invoice"]}]})["id"]
    both = {"name": "Both", **base, "properties": [], "extends": [a, b], "links": []}
    w.call("PUT", "ontology/interfaces", both)
    assert _shape(w, "Both")["links"] == [{"name": "documents", "source": "Loose", "one": True, "to": w.types["Invoice"]}]
    c = w.call("PUT", "ontology/interfaces", {"name": "Other", **base, "links": [{"name": "documents", "to": b}],
                                              "implementations": base["implementations"]}, 422)
    assert "must lead to Strict" in c["detail"]


# --------------------------------------------------------------------------- metrics and rules
def test_a_metric_counts_each_types_own_links(w):
    _metric(w)
    r = w.get("measures/busy")["result"]
    assert r["value"] == 2 and {o["id"] for o in r["objects"]} == {w.ids["C1"], w.ids["S1"]}
    _metric(w, name="idle", conditions=[{"link_type_id": "documents", "op": "is_empty"}])
    assert [o["id"] for o in w.get("measures/idle")["result"]["objects"]] == [w.ids["S2"]]


def test_a_metric_can_only_count_a_link_the_interface_names(w):
    assert "not a shared link of Party" in _metric(w, 422, conditions=[
        {"link_type_id": w.links["Customer"]["link_type_id"], "op": "is_empty"}])["detail"]


def test_a_link_between_two_of_the_same_type_is_counted_one_way(w):
    w.dg.upload(w.ws, [("people.csv", b"person_id,name\nP1,Asha\nP2,Bose\nP3,Dev\n")])
    who = next(t for t in w.get("ontology")["object_types"] if t["name"] == "Person")
    ids = {o["key"].upper(): o["id"] for o in w.get(f"objects?type_id={who['id']}&size=50")["items"]}
    for k in ("P2", "P3"):
        w.call("POST", "links", {"source_id": ids[k], "target_id": ids["P1"], "name": "reports to"})
    lt = next(x for x in w.get("ontology")["link_types"] if x["source_type_id"] == x["target_type_id"] == who["id"])
    one = {"object_type_id": who["id"], "properties": {"name": "name"}}
    iid = w.call("PUT", "ontology/interfaces", {
        "name": "Staff", "properties": [{"name": "name"}], "links": [{"name": "boss"}, {"name": "team"}],
        "implementations": [{**one, "links": {"boss": {"link_type_id": lt["id"], "direction": "out"},
                                              "team": {"link_type_id": lt["id"], "direction": "in"}}}]})["id"]
    for name, link, who_ in (("led", "boss", {"P2", "P3"}), ("leads", "team", {"P1"})):
        _metric(w, name=name, object_type_id=iid, conditions=[{"link_type_id": link, "op": "is_set"}])
        assert {o["id"] for o in w.get(f"measures/{name}")["result"]["objects"]} == {ids[k] for k in who_}


def test_a_past_day_counts_the_links_known_then(w):
    _metric(w)
    past = T.now() - timedelta(days=5)
    with w.dg.rt.engine.begin() as conn:
        for t in (T.objects, T.links):
            conn.execute(t.update().values(created_at=past, updated_at=past))
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI9,C2,900,open\n")])
    assert w.get("measures/busy")["result"]["value"] == 3
    assert w.get(f"measures/busy?on={(past + timedelta(days=2)).date()}")["result"]["value"] == 2


def test_an_upload_that_only_adds_links_moves_the_metric_in_the_preview(w):
    _metric(w)
    with w.dg.rt.engine.connect() as conn:
        assert impact._touched_measures(conn, w.ws, {w.types["Bill"]}) == ["busy"]


# --------------------------------------------------------------------------- actions
def test_one_action_changes_invoices_of_a_customer_and_bills_of_a_supplier(w):
    _action(w)
    a = w.get("action-types")["items"][0]
    assert set(a["applies_to_names"]) == {"Customer", "Supplier"} and {x["type"] for x in a["also_changes"]} == {"Invoice", "Bill"}
    here = w.get(f"action-types?object_type_id={w.types['Supplier']}")["items"][0]
    assert [x["type"] for x in here["also_changes"]] == ["Bill"]
    plan = w.get(f"action-types/stop/linked?object_id={w.ids['S1']}")["items"]
    assert [(p["type"], len(p["records"])) for p in plan] == [("Bill", 3)]
    first = _run(w, "C1")
    assert _statuses(w) == {**OPEN, "I1": "on hold"}
    second = _run(w, "S1")
    assert _statuses(w) == {**OPEN, "I1": "on hold", "B1": "on hold", "B2": "on hold", "B3": "on hold"}
    for run in (first, second):
        w.call("POST", f"action-runs/{run['id']}/undo")
    assert _statuses(w) == OPEN


def test_a_request_is_refused_when_the_interface_was_pointed_at_another_link(w):
    _action(w, requires_approval=True)
    _run(w, "S1")
    task = w.get("reviews")["items"][0]
    w.call("POST", "links", {"source_id": w.ids["S1"], "target_id": w.ids["B1"], "name": "disputes"})
    lt = next(x for x in w.get("ontology")["link_types"] if x["name"] == "disputes")
    _interface(w, own={**w.links, "Supplier": {"link_type_id": lt["id"], "direction": "out"}})
    assert "interface was changed" in w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]
    assert _statuses(w) == OPEN


def test_a_type_whose_linked_records_lack_the_property_is_left_out(w):
    w.call("PUT", "action-types", {"name": "flag", "title": "Flag bill", "object_type_id": w.types["Bill"],
                                   "edits": [{"op": "set_property", "property": "flag", "value": "yes"}]})
    _action(w, edit={"property": "flag", "only_if": None})
    a = next(x for x in w.get("action-types")["items"] if x["name"] == "stop")
    assert a["applies_to_names"] == ["Supplier"] and "'flag' is not a property of Invoice" in a["left_out"][0]
    assert "cannot be used here" in _run(w, "C1", 422)["detail"]
    assert "No type of Party can use" in _action(w, 422, edit={"property": "nothing", "only_if": None})["detail"]


def test_an_action_can_only_follow_a_link_the_interface_names(w):
    assert "not a shared link of Party" in _action(w, 422, edit={"link_type_id": w.links["Customer"]["link_type_id"]})["detail"]


def test_an_action_keeps_working_when_a_linked_property_is_renamed(w):
    _action(w)
    w.call("POST", f"ontology/types/{w.types['Bill']}/rename-property", {"property": "status", "to": "state"})
    _run(w, "S1")
    assert w.props("B1")["state"] == "on hold"
    _run(w, "C1")
    assert w.props("I1")["status"] == "on hold"


def test_a_hidden_property_on_one_side_closes_only_that_side(w):
    _action(w, requires_approval=True)
    _run(w, "S1")
    other = _run(w, "C1")
    w.call("PUT", f"ontology/types/{w.types['Bill']}/visibility", {"property": "status", "visible_to": "owner"})
    editor = w.member("ed@example.com", "editor")
    assert [r["id"] for r in w.get("action-runs", editor)["items"]] == [other["id"]]
    assert w.get("action-types", editor)["items"][0]["applies_to_names"] == ["Customer"]
    _run(w, "S2", 403, editor)


def test_usage_agents_and_the_export_show_the_shared_link(w):
    _metric(w)
    _action(w)
    used = {u["name"]: u["reads"] for u in w.get(f"ontology/types/{w.types['Bill']}/usage")["used_by"]}
    assert used["busy"] == [{"property": None, "how": "a condition on links"}]
    assert used["stop"] == [{"property": "status", "how": "changes it on linked records, a condition"}]
    party = next(i for i in _mcp(w)("datagram_ontology")[0]["interfaces"] if i["name"] == "Party")
    assert set(party["links"]["documents"]) == {"Customer", "Supplier"}
    with w.dg.rt.engine.connect() as conn:
        g = ontology_rdf(conn, w.ws)
    shared = workspace_ns(w.ws)["interface.Party.documents.link"]
    below = list(g.subjects(RDFS.subPropertyOf, shared))
    assert len(below) == 2 and all((p, OWL.inverseOf, None) in g or not str(p).endswith(".back") for p in below)


# --------------------------------------------------------------------------- following it
def _document(w):
    """Document covers invoices and bills, and has the party that each belongs to. Documents of a Party lead to it."""
    turned = {n: {**way, "direction": "in" if way["direction"] == "out" else "out"} for n, way in w.links.items()}
    body = {"name": "Document", "properties": [{"name": "amount", "type": "integer"}, {"name": "status"}], "links": [{"name": "party"}],
            "implementations": [{"object_type_id": w.types[far], "properties": {"amount": "amount", "status": "status"}, "links": {"party": turned[near]}}
                                for near, far in (("Customer", "Invoice"), ("Supplier", "Bill"))]}
    iid = w.call("PUT", "ontology/interfaces", body)["id"]
    _rule(w, to=iid)
    return iid


def _explore(w, *steps, status=200, client=None, **over):
    return w.call("POST", "explore", {"steps": [{"object_type_id": t, "link": link, "conditions": c} for t, link, c in steps], **over}, status, client)


def _titles(w, out):
    keys = {i: k for k, i in w.ids.items()}
    return sorted(keys[o["id"]] for o in out["objects"])


@pytest.fixture(params=["read", "database"])
def way(request, monkeypatch):
    if request.param == "database":
        monkeypatch.setattr(E, "COUNT_LINKS_UP_TO", -1)


def test_explore_goes_on_over_a_shared_link(w, way):
    pune = [{"property": "city", "op": "eq", "value": "Pune"}]
    at_first = _explore(w, (w.party, None, pune))
    assert {(x["link"], x["type"]) for x in at_first["links"]} == {("documents", "Bill"), ("documents", "Invoice")}
    assert {x["count"] for x in at_first["links"]} <= {2, 3, None}
    bills = _explore(w, (w.party, None, pune), (w.types["Bill"], "documents", [{"property": "amount", "op": "gt", "value": 55}]))
    assert _titles(w, bills) == ["B2", "B3"] and [s["total"] for s in bills["steps"]] == [2, 2]

    document = _document(w)
    assert [(x["link"], x["type"]) for x in _explore(w, (w.party, None, []))["links"]] == [("documents", "Document")]
    both = _explore(w, (w.party, None, pune), (document, "documents", [{"property": "status", "op": "eq", "value": "open"}]))
    assert _titles(w, both) == ["B1", "B2", "B3", "I1"] and both["type"]["name"] == "Document"
    back = _explore(w, (document, None, [{"property": "amount", "op": "gte", "value": 200}]), (w.types["Customer"], "party", []), (w.types["Invoice"], w.links["Customer"]["link_type_id"], []))
    assert _titles(w, back) == ["I1", "I2", "I3"]
    assert "no such link" in _explore(w, (w.party, None, []), (w.types["Bill"], "documents", []), status=422)["detail"]
    assert "no such link" in _explore(w, (document, None, []), (w.party, "party", []), status=422)["detail"]  # it does not say that it leads to one
    assert "no such link" in _explore(w, (w.types["Customer"], None, []), (document, w.links["Customer"]["link_type_id"], []), status=422)["detail"]
    assert "no such link" in _explore(w, (w.party, None, []), (w.types["Invoice"], w.links["Customer"]["link_type_id"], []), status=422)["detail"]


def test_both_directions_of_one_link_type_are_told_apart(w):
    """The same link type stands for one shared link on both of its ends."""
    lt = w.links["Customer"]
    end = {"Customer": lt, "Invoice": {**lt, "direction": "in" if lt["direction"] == "out" else "out"}}
    iid = w.call("PUT", "ontology/interfaces", {"name": "Either", "properties": [{"name": "said"}], "links": [{"name": "other"}], "implementations": [
        {"object_type_id": w.types[n], "properties": {"said": p}, "links": {"other": end[n]}} for n, p in (("Customer", "city"), ("Invoice", "status"))]})["id"]
    of = [{"property": "said", "op": "in", "value": ["Goa", "paid"]}]
    assert _titles(w, _explore(w, (iid, None, of), (w.types["Invoice"], "other", []))) == ["I3"]
    assert _titles(w, _explore(w, (iid, None, of), (w.types["Customer"], "other", []))) == ["C1"]


def test_a_saved_page_says_when_the_shared_link_is_gone(w):
    w.call("PUT", "explorations", {"name": "Bills", "explored": {"steps": [
        {"object_type_id": w.party, "conditions": []}, {"object_type_id": w.types["Bill"], "link": "documents", "conditions": []}]}})
    assert w.get("explorations")["items"][0]["problem"] is None
    _interface(w, own={}, links=[])
    assert w.get("explorations")["items"][0]["problem"]


def test_a_member_who_sees_only_some_records_follows_no_shared_link(w):
    viewer = w.member("v@example.com", "viewer")
    steps = (w.party, None, []), (w.types["Bill"], "documents", [])
    assert _explore(w, *steps, client=viewer)["total"] == 3
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "v@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.types["Customer"], "property": "city", "values": ["Pune"]}], "measures": []})
    _explore(w, *steps, status=404, client=viewer)
