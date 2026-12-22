"""Interfaces: one shape over several types, read by search, metrics, questions, agents and exports."""
from __future__ import annotations

import json

import pytest
from rdflib import OWL, RDF, RDFS

from dragdata.datagram.profiling import is_id_like
from dragdata.datagram.semantic_export import ontology_rdf, workspace_ns

from .conftest import H
from .test_actions import Client, _mcp

CUSTOMERS = b"customer_id,name,city,phone\nC1,Asha Traders,Pune,98200 11111\nC2,Bose Metals,Goa,98200 22222\n"
SUPPLIERS = b"supplier_id,supplier_name,town_city,mobile_no\nS1,Kohinoor Plastics,Pune,98200 33333\nS2,Dev Alloys,,98200 44444\n"


@pytest.fixture
def w(dg):
    c = Client.__new__(Client)
    c.dg, c.c, c.ws = dg, dg.client, dg.workspace()
    dg.upload(c.ws, [("customers.csv", CUSTOMERS), ("suppliers.csv", SUPPLIERS)])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    return c


def _party(w, **over):
    s = {i["object_type_id"]: i["properties"] for i in w.get("ontology/interfaces/suggestion")["suggestion"]["implementations"]}
    return {"name": "Party", "description": "", "properties": [
        {"name": "name", "required": True}, {"name": "phone"}, {"name": "city"}],
        "implementations": [{"object_type_id": t, "properties": m} for t, m in s.items()], **over}


@pytest.fixture
def party(w):
    w.party = w.call("PUT", "ontology/interfaces", _party(w))["id"]
    return w


def _metric(w, status=200, **over):
    return w.call("PUT", "measures", {"kind": "metric", "name": "by_city", "title": "Parties by city",
                                      "object_type_id": w.party, "group_by": "city", **over}, status)


def test_a_party_is_suggested_from_differently_named_columns_and_only_until_it_exists(w):
    s = w.get("ontology/interfaces/suggestion")["suggestion"]
    assert [p["name"] for p in s["properties"]] == ["name", "phone", "city"]
    maps = {i["object_type_id"]: i["properties"] for i in s["implementations"]}
    assert maps[w.types["Customer"]["id"]] == {"name": "name", "phone": "phone", "city": "city"}
    assert set(maps[w.types["Supplier"]["id"]]) == {"name", "phone", "city"}
    assert w.get("ontology")["interfaces"] == []  # nothing is saved by looking
    w.call("PUT", "ontology/interfaces", s)
    assert w.get("ontology/interfaces/suggestion")["suggestion"] is None


def test_objects_come_back_under_the_shared_names(party):
    items = party.get(f"objects?type_id={party.party}")["items"]
    assert {(i["type"], i["shared"]["name"], i["shared"].get("city")) for i in items} == {
        ("Customer", "Asha Traders", "Pune"), ("Customer", "Bose Metals", "Goa"),
        ("Supplier", "Kohinoor Plastics", "Pune"), ("Supplier", "Dev Alloys", None)}


def test_a_metric_and_a_rule_span_both_types(party):
    _metric(party)
    r = party.get("measures/by_city")
    assert r["object_type"] == "Party" and r["result"]["value"] == 4
    assert {(g["group"], g["value"]) for g in r["result"]["groups"]} == {("Pune", 2), ("Goa", 1), (None, 1)}
    party.call("PUT", "measures", {"kind": "rule", "name": "no_city", "title": "Parties with no city", "object_type_id": party.party,
                                   "conditions": [{"property": "city", "op": "is_empty"}]})
    assert [o["title"] for o in party.get("measures/no_city")["result"]["objects"]] == ["Dev Alloys"]
    link = {"conditions": [{"link_type_id": "x", "op": "is_empty"}]}
    assert "Links belong" in _metric(party, 422, **link)["detail"]


def test_questions_and_agents_can_say_party(party):
    assert party.call("POST", "ask", {"question": "how many parties?"})["answer"].startswith("4 Party")
    assert len(party.call("POST", "ask", {"question": "list all parties"})["nodes"]) == 4
    call = _mcp(party)
    onto = call("datagram_ontology")[0]
    assert onto["interfaces"][0]["name"] == "Party" and set(onto["interfaces"][0]["types"]) == {"Customer", "Supplier"}
    found = call("datagram_search", query="pune", type="party")[0]["results"]
    assert {o["title"] for o in found} == {"Asha Traders", "Kohinoor Plastics"}


def test_a_hidden_property_stays_hidden_through_the_interface(party):
    _metric(party, name="phones", title="Phones", group_by=None, aggregate="count_distinct", property="phone")
    party.call("PUT", f"ontology/types/{party.types['Customer']['id']}/visibility", {"property": "phone", "visible_to": "editor"})
    viewer = party.member("viewer@example.com", "viewer")
    base = f"/api/dg/workspaces/{party.ws}/"
    items = viewer.get(base + f"objects?type_id={party.party}", headers=H).json()["items"]
    assert "98200 11111" not in json.dumps(items) and "98200 33333" in json.dumps(items)
    m = viewer.get(base + "measures/phones", headers=H).json()
    assert m["result"] is None and "hidden" in m["problem"]


@pytest.mark.parametrize("change,says", [
    ({"properties": [{"name": "name"}, {"name": "phone"}, {"name": "city"}, {"name": "fax"}]}, "fax"),
    ({"properties": [{"name": "name", "type": "decimal"}, {"name": "phone"}, {"name": "city"}]}, "decimal"),
    ({"properties": [{"name": "name"}, {"name": "phone"}]}, "city"),
    ({"name": "Customer"}, "already called"),
])
def test_definitions_that_cannot_work_are_refused(w, change, says):
    r = w.dg.client.put(f"/api/dg/workspaces/{w.ws}/ontology/interfaces", json=_party(w, **change), headers=H)
    assert r.status_code in (409, 422) and says in r.text


def test_a_required_property_must_be_provided_by_every_type(w):
    body = _party(w)
    del body["implementations"][0]["properties"]["name"]
    r = w.call("PUT", "ontology/interfaces", body, 422)
    assert "does not say which property is its name" in r["detail"]


def test_a_later_change_is_reported_not_miscounted(party):
    _metric(party)
    sid = party.types["Supplier"]["id"]
    party.call("PATCH", f"ontology/types/{sid}", {"status": "rejected"})
    assert "Supplier" in party.get("ontology")["interfaces"][0]["problem"]
    m = party.get("measures/by_city")
    assert m["result"] is None and "needs attention" in m["problem"]


def test_an_interface_in_use_is_protected(party):
    _metric(party)
    body = _party(party) if party.get("ontology/interfaces/suggestion")["suggestion"] else None
    assert body is None
    current = party.get("ontology")["interfaces"][0]
    without_city = {"name": "Party", "properties": [p for p in current["properties"] if p["name"] != "city"], "implementations": [
        {**i, "properties": {k: v for k, v in i["properties"].items() if k != "city"}} for i in current["implementations"]]}
    assert "city" in party.call("PUT", "ontology/interfaces", without_city, 409)["detail"]
    party.call("DELETE", "ontology/interfaces/Party", None, 409)
    party.call("DELETE", "measures/by_city")
    assert party.call("PUT", "ontology/interfaces", without_city)["id"] == party.party
    party.call("DELETE", "ontology/interfaces/Party")
    assert party.get("ontology")["interfaces"] == []


def test_viewers_read_but_do_not_change(party):
    viewer = party.member("viewer@example.com", "viewer")
    party.call("DELETE", "ontology/interfaces/Party", None, 403, viewer)


def test_the_owl_export_puts_the_interface_above_its_types(party):
    with party.dg.rt.engine.connect() as conn:
        g = ontology_rdf(conn, party.ws)
    ns = workspace_ns(party.ws)
    assert (ns["interface.Party"], RDF.type, OWL.Class) in g
    assert set(g.subjects(RDFS.subClassOf, ns["interface.Party"])) == {ns["Customer"], ns["Supplier"]}
    assert (ns["Customer.city"], RDFS.subPropertyOf, ns["interface.Party.city"]) in g


def test_a_phone_number_column_is_a_property_not_a_link_to_a_new_type(w):
    assert set(w.types) == {"Customer", "Supplier"}
    kinds = {p["name"]: p for p in w.types["Supplier"]["properties"]}
    assert "mobileNo" in kinds and "identifier" not in kinds["mobileNo"]["semantic"]


@pytest.mark.parametrize("column,refers", [
    ("Mobile No", False), ("phone_number", False), ("Alt Contact No.", False), ("PIN Code", False), ("ZipCode", False),
    ("contact_id", True), ("Invoice No", True), ("order_number", True), ("HSN Code", True), ("id", True)])
def test_which_columns_refer_to_something(column, refers):
    assert is_id_like(column) is refers
