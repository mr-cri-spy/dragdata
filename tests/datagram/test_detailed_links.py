"""Links that carry details: read through the records in between, on a page, in Explore, by agents and in the export."""
from __future__ import annotations

import pytest

from dragdata.datagram import explore
from dragdata.datagram.row_limits import Rows
from dragdata.datagram.visibility import EVERYTHING

from .test_actions import Client, _mcp

LINES = b"line_id,customer_id,product_id,quantity,sold_on\nL1,C1,P1,5,2026-01-02\nL2,C1,P2,50,2026-02-03\nL3,C2,P1,7,2026-03-04\nL4,C1,P1,9,2026-04-05\n"


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("products.csv", b"product_id,name,colour\nP1,Bolt,red\nP2,Nut,blue\n")])
    dg.upload(c.ws, [("lines.csv", LINES)])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    onto = c.get("ontology")
    c.t = {t["name"]: t["id"] for t in onto["object_types"]}
    c.lines = next(i for n, i in c.t.items() if n not in ("Customer", "Product"))
    far = lambda lt: {lt["source_type_id"], lt["target_type_id"]} - {c.lines}  # noqa: E731
    c.to = {next(iter(far(lt))): lt["id"] for lt in onto["link_types"] if c.lines in (lt["source_type_id"], lt["target_type_id"])}
    c.cl, c.pl = c.to[c.t["Customer"]], c.to[c.t["Product"]]
    return c


def _save(w, status=200, client=None, **over):
    return w.call("PUT", "ontology/detailed-links", {"name": "bought", "through": w.lines, "from_link": w.cl, "to_link": w.pl, **over}, status, client)


def _on(w, key, client=None):
    return w.call("GET", f"objects/{w.ids[key]}", None, 200, client)["detailed_links"]


def _explore(w, *details, start="Customer", conditions=(), status=200, client=None, **over):
    end = {"Customer": "Product", "Product": "Customer"}[start]
    return w.call("POST", "explore", {"steps": [{"object_type_id": w.t[start], "conditions": list(conditions)}, {
        "object_type_id": w.t[end], "link": w.bought, "details": list(details), **over}]}, status, client)


@pytest.fixture
def b(w):
    w.bought = _save(w)["id"]
    return w


def test_both_ends_show_the_other_with_the_details(b):
    one, = _on(b, "C1")
    assert (one["name"], one["back"], one["type"], one["total"]) == ("bought", False, "Product", 3)
    assert set(one["columns"]) == {"quantity", "soldOn"}  # not the numbers that only say which records are joined
    at = one["columns"].index("quantity")
    assert sorted((i["other"]["title"], float(i["values"][at]), i["record"]["id"]) for i in one["items"]) == sorted(
        [("Bolt", 5, b.ids["L1"]), ("Bolt", 9, b.ids["L4"]), ("Nut", 50, b.ids["L2"])])
    other, = _on(b, "P1")
    assert other["back"] and {i["other"]["id"] for i in other["items"]} == {b.ids["C1"], b.ids["C2"]}
    assert _on(b, "L1") == []


def test_it_follows_the_records_in_between(b, dg):
    dg.upload(b.ws, [("more.csv", b"line_id,customer_id,product_id,quantity\nL5,C2,P2,1\n")])
    assert {i["other"]["title"] for i in _on(b, "C2")[0]["items"]} == {"Bolt", "Nut"}
    b.call("POST", f"objects/{b.ids['L3']}/delete")
    assert [i["other"]["title"] for i in _on(b, "C2")[0]["items"]] == ["Nut"]


def test_explore_follows_it_and_filters_by_the_details(b):
    found = b.call("POST", "explore", {"steps": [{"object_type_id": b.t["Customer"], "conditions": []}]})
    way = next(x for x in found["links"] if x["link"] == b.bought)
    assert (way["type"], way["count"], way["back"]) == ("Product", 2, False)
    assert _explore(b)["total"] == 2
    many = _explore(b, {"property": "quantity", "op": "gt", "value": 8})
    assert many["total"] == 2
    assert {p["name"] for p in many["steps"][1]["through"]["properties"]} >= {"quantity", "soldOn"}
    assert [o["title"] for o in _explore(b, {"property": "quantity", "op": "gt", "value": 10})["objects"]] == ["Nut"]
    back = _explore(b, {"property": "quantity", "op": "eq", "value": 7}, start="Product")
    assert [o["id"] for o in back["objects"]] == [b.ids["C2"]]
    # The details are asked of one and the same line, and only of lines of the objects in the step before.
    assert _explore(b, {"property": "quantity", "op": "eq", "value": 7}, conditions=[{"property": "name", "op": "eq", "value": "nobody"}])["total"] == 0


@pytest.mark.parametrize("sees", [None, ("C1", "C2"), ("C2",)])
def test_the_database_finds_the_same_as_when_every_record_is_read(b, monkeypatch, sees):
    rows = Rows() if sees is None else Rows([{"object_type_id": b.lines, "property": "customerId", "values": [*sees]}, *(
        {"object_type_id": b.t[n], "property": None, "values": []} for n in ("Customer", "Product"))])
    monkeypatch.setattr(explore, "COUNT_LINKS_UP_TO", 0)
    whole, used = explore._whole, []
    with b.dg.rt.engine.begin() as conn:
        for start, end in (("Customer", "Product"), ("Product", "Customer")):
            for details in ([], [{"property": "quantity", "op": "eq", "value": 7}], [{"property": "quantity", "op": "in", "value": [5, 50]}, {"property": "soldOn", "op": "gte", "value": "2026-02-01"}]):
                x = explore.Exploration(steps=[{"object_type_id": b.t[start]}, {"object_type_id": b.t[end], "link": b.bought, "details": details}])
                monkeypatch.setattr(explore, "_whole", lambda *a: used.append(whole(*a)) or used[-1])
                quick = explore.run(conn, b.ws, x, EVERYTHING, rows)
                monkeypatch.setattr(explore, "_whole", lambda *a: None)
                assert quick == explore.run(conn, b.ws, x, EVERYTHING, rows), (start, details)
        assert all((u is not None) == (conn.dialect.name == "postgresql") for u in used) and len(used) == 6


def test_a_step_that_makes_no_sense_is_refused(b):
    b.call("POST", "explore", {"steps": [{"object_type_id": b.t["Customer"]}, {"object_type_id": b.lines, "link": b.bought}]}, 422)
    b.call("POST", "explore", {"steps": [{"object_type_id": b.t["Customer"]}, {
        "object_type_id": b.lines, "link": b.cl, "details": [{"property": "quantity", "op": "gt", "value": 1}]}]}, 422)
    _explore(b, {"property": "nothing", "op": "gt", "value": 1}, status=422)


def test_a_hidden_detail_is_not_told(b):
    v = b.member("v@example.com", "viewer")
    b.call("PUT", f"ontology/types/{b.lines}/visibility", {"property": "quantity", "visible_to": "editor"})
    assert _on(b, "C1", v)[0]["columns"] == ["soldOn"] and "50" not in str(_on(b, "C1", v)[0]["items"][-1]["values"])
    _explore(b, {"property": "quantity", "op": "gt", "value": 1}, status=403, client=v)
    assert "quantity" not in str(_explore(b, client=v)["steps"])


def test_a_limited_member_sees_only_their_records(b):
    v = b.member("v@example.com", "viewer")
    who = next(m["id"] for m in b.get("members")["items"] if m["email"] == "v@example.com")
    sees = [{"object_type_id": b.t["Customer"], "property": None, "values": []}, {"object_type_id": b.lines, "property": None, "values": []}]
    b.call("PUT", f"members/{who}/limit", {"sees": sees, "measures": []})
    assert _on(b, "C1", v) == []
    b.call("PUT", f"members/{who}/limit", {"sees": [*sees, {"object_type_id": b.t["Product"], "property": "colour", "values": ["blue"]}], "measures": []})
    assert [i["other"]["title"] for i in _on(b, "C1", v)[0]["items"]] == ["Nut"]


def test_what_cannot_be_one(w):
    assert "two different" in _save(w, 422, to_link=w.cl)["detail"]
    assert "does not lead" in _save(w, 422, through=w.t["Customer"])["detail"]
    _save(w, 422, to_link="lt_no")
    _save(w, 422, name=" ")
    _save(w, 403, client=w.member("v@example.com", "viewer"))


def test_change_by_name_and_delete(b):
    assert _save(b, name="Bought", from_link=b.pl, to_link=b.cl)["id"] == b.bought
    one, = b.get("ontology")["detailed_links"]
    assert (one["name"], one["from_type"], one["problem"]) == ("Bought", b.t["Product"], None)
    assert _on(b, "C1")[0]["back"]
    b.call("DELETE", "ontology/detailed-links/bought")
    b.call("DELETE", "ontology/detailed-links/bought", None, 404)
    assert _on(b, "C1") == [] and [v["change"]["op"] for v in b.get("ontology")["versions"][:3]] == [
        "delete_detailed_link", "save_detailed_link", "save_detailed_link"]


def test_an_editors_change_waits_where_the_workspace_asks_for_that(w):
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    e = w.member("e@example.com", "editor")
    assert _save(w, client=e)["proposed"]
    task = next(r for r in w.get("reviews")["items"] if r["kind"] == "definition")
    assert "bought" in task["title"] and w.get("ontology")["detailed_links"] == []
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert len(_on(w, "C1")) == 1


def test_a_saved_exploration_follows_a_rename_and_says_when_the_link_is_gone(b):
    steps = [{"object_type_id": b.t["Customer"]}, {"object_type_id": b.t["Product"], "link": b.bought,
                                                   "details": [{"property": "quantity", "op": "gt", "value": 10}]}]
    b.call("PUT", "explorations", {"name": "Large", "explored": {"steps": steps}})
    b.call("PUT", "explorations", {"name": "Plain", "explored": {"steps": steps[:1]}})
    assert "details" not in str(next(x for x in b.get("explorations")["items"] if x["name"] == "Plain"))  # an older version can read it
    reads = b.get(f"ontology/types/{b.lines}/usage")["used_by"]
    assert any(u["title"] == "Large" and "quantity" in {r["property"] for r in u["reads"]} for u in reads)
    b.call("POST", f"ontology/types/{b.lines}/rename-property", {"property": "quantity", "to": "pieces"})
    kept = next(x for x in b.get("explorations")["items"] if x["name"] == "Large")["explored"]
    assert kept["steps"][1]["details"][0]["property"] == "pieces"
    assert b.call("POST", "explore", kept)["total"] == 1
    b.call("DELETE", "ontology/detailed-links/bought")
    assert next(x for x in b.get("explorations")["items"] if x["name"] == "Large")["problem"]


def test_agents_and_the_export_know_it(b, dg):
    from rdflib import OWL, RDFS, Graph, Literal
    from rdflib.collection import Collection

    from dragdata.datagram.semantic_export import ontology_turtle
    assert _mcp(b)("datagram_ontology")[0]["links_with_details"][0] | {"links": 0} == {
        "name": "bought", "from": "Customer", "to": "Product", "details_on": next(n for n, i in b.t.items() if i == b.lines), "links": 0}
    assert _mcp(b)("datagram_get_object", object_id=b.ids["C1"])[0]["detailed_links"][0]["total"] == 3
    with dg.rt.engine.connect() as conn:
        g = Graph().parse(data=ontology_turtle(conn, b.ws))
    p = next(g.subjects(RDFS.label, Literal("bought")))
    steps = list(Collection(g, g.value(p, OWL.propertyChainAxiom)))
    assert len(steps) == 2
    assert sum(g.value(s, OWL.inverseOf) is not None for s in steps) == 1  # to the line against its link, then along the other one
