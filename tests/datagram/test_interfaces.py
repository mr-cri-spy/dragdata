"""Interfaces: one shape over several types, read by search, metrics, questions, agents and exports."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from rdflib import OWL, RDF, RDFS

from dragdata.datagram.actions import ActionError
from dragdata.datagram.interfaces import InterfaceDefinition, _resolve, save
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
    assert "not a shared link of Party" in _metric(party, 422, **link)["detail"]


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


# --------------------------------------------------------------------------- one interface over another
@pytest.fixture
def buyer(party):
    """Buyer has all of Party's properties and a code of its own, and only Customer is one."""
    party.cid, party.sid = (party.types[n]["id"] for n in ("Customer", "Supplier"))
    party.body = {"name": "Buyer", "extends": [party.party], "properties": [{"name": "code"}], "implementations": [
        {"object_type_id": party.cid, "properties": {"name": "name", "phone": "phone", "city": "city", "code": "customerId"}}]}
    party.buyer = party.call("PUT", "ontology/interfaces", party.body)["id"]
    return party


def _shapes(w):
    return {i["name"]: i for i in w.get("ontology")["interfaces"]}


def _own(w, name, **over):
    i = _shapes(w)[name]
    return {"name": name, "extends": i["extends"], **i["own"], **over}


def test_an_interface_gets_the_properties_of_the_one_it_extends(buyer):
    b = _shapes(buyer)["Buyer"]
    assert b["problem"] is None and [(p["name"], p.get("source")) for p in b["properties"]] == [
        ("name", "Party"), ("phone", "Party"), ("city", "Party"), ("code", None)]
    assert [p["name"] for p in b["own"]["properties"]] == ["code"]
    items = buyer.get(f"objects?type_id={buyer.buyer}")["items"]
    assert {(i["shared"]["city"], i["shared"]["code"]) for i in items} == {("Pune", "C1"), ("Goa", "C2")}


def test_the_one_above_covers_the_types_of_the_one_below_and_counts_each_object_once(buyer):
    _metric(buyer)
    assert buyer.get("measures/by_city")["result"]["value"] == 4  # Customer is named by both
    only_suppliers = [i for i in _own(buyer, "Party")["implementations"] if i["object_type_id"] == buyer.sid]
    buyer.call("PUT", "ontology/interfaces", _own(buyer, "Party", implementations=only_suppliers))
    party = {i["object_type_id"]: i for i in _shapes(buyer)["Party"]["implementations"]}
    assert party[buyer.cid] == {"object_type_id": buyer.cid, "source": "Buyer",
                                "properties": {"name": "name", "phone": "phone", "city": "city"}, "links": {}}  # not code
    assert buyer.get("measures/by_city")["result"]["value"] == 4


def test_a_metric_can_use_an_inherited_property_which_is_then_protected(buyer):
    _metric(buyer, object_type_id=buyer.buyer)
    assert buyer.get("measures/by_city")["result"]["value"] == 2
    p = _own(buyer, "Party")
    less = {**p, "properties": [x for x in p["properties"] if x["name"] != "city"], "implementations": [
        {**i, "properties": {k: v for k, v in i["properties"].items() if k != "city"}} for i in p["implementations"]]}
    assert "'Parties by city' uses city" in buyer.call("PUT", "ontology/interfaces", less, 409)["detail"]
    buyer.call("DELETE", "measures/by_city")
    buyer.call("PUT", "ontology/interfaces", less)
    shapes = _shapes(buyer)
    assert [p["name"] for p in shapes["Buyer"]["properties"]] == ["name", "phone", "code"]
    assert shapes["Buyer"]["problem"] is None and shapes["Party"]["problem"] is None


def test_a_hidden_property_stays_hidden_through_the_one_above(buyer):
    buyer.call("PUT", "ontology/interfaces", _own(buyer, "Party", implementations=[
        i for i in _own(buyer, "Party")["implementations"] if i["object_type_id"] == buyer.sid]))
    buyer.call("PUT", f"ontology/types/{buyer.cid}/visibility", {"property": "phone", "visible_to": "editor"})
    viewer = buyer.member("viewer@example.com", "viewer")
    for shape in (buyer.party, buyer.buyer):
        text = viewer.get(f"/api/dg/workspaces/{buyer.ws}/objects?type_id={shape}", headers=H).text
        assert "Asha Traders" in text and "98200 11111" not in text


def test_parts_that_do_not_fit_together_are_refused(buyer):
    def refused(body, says):
        r = buyer.dg.client.put(f"/api/dg/workspaces/{buyer.ws}/ontology/interfaces", json=body, headers=H)
        assert r.status_code in (409, 422) and says in r.text, r.text
    b = buyer.body
    refused(_own(buyer, "Party", extends=[buyer.buyer]), "extend each other")
    refused({**b, "extends": [buyer.buyer]}, "cannot extend itself")
    refused({**b, "extends": ["if_nothing"]}, "does not exist")
    refused({**b, "properties": [{"name": "Phone"}]}, "already comes from Party")
    refused({**b, "extends": []}, "is not a property of this interface")
    moved = [{"object_type_id": buyer.cid, "properties": {**b["implementations"][0]["properties"], "city": "name"}}]
    refused({**b, "implementations": moved}, "Customer is matched differently")
    refused({"name": "Empty", "properties": [{"name": "a"}], "implementations": []}, "at least one object type")
    refused({"name": "Empty", "properties": [], "implementations": []}, "at least one property")
    assert "Buyer extends Party" in buyer.call("DELETE", "ontology/interfaces/Party", None, 409)["detail"]
    assert all(i["problem"] is None for i in _shapes(buyer).values())


def test_a_name_from_two_interfaces_must_be_the_same_kind(buyer):
    def other(name, prop, kind):
        return buyer.call("PUT", "ontology/interfaces", {"name": name, "properties": [{"name": prop, "type": kind}],
                          "implementations": [{"object_type_id": buyer.cid, "properties": {prop: "city"}}]})["id"]
    same = other("Place", "city", "text")
    buyer.call("PUT", "ontology/interfaces", {**buyer.body, "extends": [buyer.party, same]})
    assert [p["name"] for p in _shapes(buyer)["Buyer"]["properties"]] == ["name", "phone", "city", "code"]
    with buyer.dg.rt.engine.begin() as conn:  # as if it had been saved at the same moment
        import sqlalchemy as sa

        from dragdata.datagram import db as T
        row = conn.execute(sa.select(T.interfaces).where(T.interfaces.c.id == same)).one()
        conn.execute(T.interfaces.update().where(T.interfaces.c.id == same).values(definition={
            **row.definition, "properties": [{"name": "city", "type": "date", "required": False}]}))
    assert "city is a text in Party and a date in Place" in _shapes(buyer)["Buyer"]["problem"]


def test_exports_and_agents_see_which_one_extends_which(buyer):
    with buyer.dg.rt.engine.connect() as conn:
        g = ontology_rdf(conn, buyer.ws)
    ns = workspace_ns(buyer.ws)
    assert (ns["interface.Buyer"], RDFS.subClassOf, ns["interface.Party"]) in g
    assert (ns["interface.Buyer.city"], RDFS.subPropertyOf, ns["interface.Party.city"]) in g
    assert {i["name"]: i["extends"] for i in _mcp(buyer)("datagram_ontology")[0]["interfaces"]} == {"Buyer": ["Party"], "Party": []}


def test_an_interface_that_extends_nothing_is_stored_as_before(party):
    import sqlalchemy as sa

    from dragdata.datagram import db as T
    with party.dg.rt.engine.connect() as conn:
        assert "extends" not in conn.execute(sa.select(T.interfaces.c.definition)).scalar_one()


def _below_only(w):
    """Party covers suppliers itself, and customers only through Buyer."""
    w.call("PUT", "ontology/interfaces", _own(w, "Party", implementations=[
        i for i in _own(w, "Party")["implementations"] if i["object_type_id"] == w.sid]))


def test_the_one_above_does_not_lose_its_last_type(buyer):
    buyer.call("PUT", "ontology/interfaces", _own(buyer, "Party", implementations=[]))
    alone = {"name": "Buyer", "extends": [], "properties": [{"name": "code"}],
             "implementations": [{"object_type_id": buyer.cid, "properties": {"code": "customerId"}}]}
    for r in (buyer.call("PUT", "ontology/interfaces", alone, 409), buyer.call("DELETE", "ontology/interfaces/Buyer", None, 409)):
        assert "Party would stop working" in r["detail"] and "at least one object type" in r["detail"]


def test_a_metric_does_not_quietly_lose_a_type_it_reads_through_another_interface(buyer):
    _below_only(buyer)
    _metric(buyer)
    assert "would no longer cover Customer" in buyer.call("DELETE", "ontology/interfaces/Buyer", None, 409)["detail"]
    buyer.call("DELETE", "measures/by_city")
    buyer.call("DELETE", "ontology/interfaces/Buyer")
    assert [i["object_type_id"] for i in _shapes(buyer)["Party"]["implementations"]] == [buyer.sid]


def test_a_page_that_does_not_know_about_extending_cannot_undo_it(buyer):
    old_page = {k: v for k, v in _shapes(buyer)["Buyer"].items() if k in ("name", "description", "implementations")}
    old_page["properties"] = [{k: p[k] for k in ("name", "type", "required")} for p in _shapes(buyer)["Buyer"]["properties"]]
    assert "Reload the page" in buyer.call("PUT", "ontology/interfaces", old_page, 409)["detail"]
    assert _shapes(buyer)["Buyer"]["extends"] == [buyer.party]
    buyer.call("PUT", "ontology/interfaces", {**old_page, "extends": []})
    assert _shapes(buyer)["Buyer"]["extends"] == []


def test_names_from_two_interfaces_may_not_differ_only_in_capitals(buyer):
    other = buyer.call("PUT", "ontology/interfaces", {"name": "Place", "properties": [{"name": "City"}], "implementations": [
        {"object_type_id": buyer.cid, "properties": {"City": "city"}}]})["id"]
    both = {**buyer.body, "extends": [buyer.party, other]}
    assert "differ only in capital letters" in buyer.call("PUT", "ontology/interfaces", both, 422)["detail"]


def test_an_agent_is_told_about_an_interface_it_cannot_use(buyer):
    _below_only(buyer)
    buyer.call("PATCH", f"ontology/types/{buyer.sid}", {"status": "rejected"})
    seen = _mcp(buyer)("datagram_ontology")[0]
    assert {i["name"]: i["extends"] for i in seen["interfaces"]} == {"Buyer": ["Party"]}
    assert seen["interfaces_to_repair"] == [{"name": "Party", "problem": "Supplier is no longer in the ontology"}]


def _d(name, *extends, types=()):
    return {"name": name, "extends": list(extends), "properties": [{"name": f"p{name}", "type": "text", "required": False}],
            "implementations": [{"object_type_id": t, "properties": {}} for t in types]}


def test_many_paths_to_one_interface_are_followed_once():
    # Every layer extends both of the layer above. Walked path by path this would take 2**60 steps.
    rows = {"0a": _d("0a"), "0b": _d("0b")}
    for n in range(1, 60):
        rows |= {f"{n}{x}": _d(f"{n}{x}", f"{n - 1}a", f"{n - 1}b", f"{n - 1}a", types=("t",) if n == 59 else ()) for x in "ab"}
    shapes = _resolve(rows)
    assert len(shapes["59a"]["properties"]) == 119 and [i["object_type_id"] for i in shapes["0a"]["implementations"]] == ["t"]
    assert not any(s["clash"] for s in shapes.values())


def test_a_long_chain_and_a_circle_are_both_read():
    chain = {str(n): _d(f"C{n}", *([str(n - 1)] if n else [])) for n in range(1500)}
    assert len(_resolve(chain)["1499"]["properties"]) == 1500
    shapes = _resolve({"a": _d("A", "b"), "b": _d("B", "a"), "c": _d("C", "a")})
    assert "extend each other" in shapes["a"]["clash"][0] and "extend each other" in shapes["b"]["clash"][0]
    assert shapes["c"]["clash"] is None and {p["name"] for p in shapes["c"]["properties"]} == {"pA", "pC"}


def test_two_people_cannot_make_a_circle_at_the_same_moment(buyer):
    engine = buyer.dg.rt.engine
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    who = {"id": "u", "email": "a@example.com"}
    place = {"name": "Place", "properties": [{"name": "town"}], "implementations": [
        {"object_type_id": buyer.cid, "properties": {"town": "city"}}]}
    pid = buyer.call("PUT", "ontology/interfaces", place)["id"]
    place["implementations"][0]["properties"] |= {"name": "name", "phone": "phone", "city": "city"}
    party = _own(buyer, "Party", extends=[pid])

    def the_other_way():
        with engine.begin() as conn:
            save(conn, buyer.ws, InterfaceDefinition(**party), who)

    with ThreadPoolExecutor(1) as pool:
        with engine.begin() as conn:
            save(conn, buyer.ws, InterfaceDefinition(**{**place, "extends": [buyer.party]}), who)
            waiting = pool.submit(the_other_way)
            with pytest.raises(TimeoutError):
                waiting.result(1)
        with pytest.raises(ActionError, match="extend each other"):
            waiting.result(20)
