"""Changes to definitions that an owner reviews: tried when asked for, shown with their effect, and made only on approval."""
from __future__ import annotations

import pytest

from .conftest import says
from .test_actions import Client


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [
        ("invoices.csv", b"invoice_id,customer_id,amount,paid,status\nI1,C1,100,40,open\nI2,C1,200,200,paid\nI3,C2,70,,open\n")])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    c.inv = c.types["Invoice"]["id"]
    c.ed = c.member("ed@example.test", "editor")
    c.due = {"kind": "metric", "name": "due", "title": "Still to pay", "object_type_id": c.inv, "aggregate": "sum", "property": "amount"}
    c.call("PUT", "measures", c.due)
    c.call("PATCH", "", {"settings": {"review_definitions": True}})
    return c


def _ask(w, method, path, body=None, status=200):
    return w.call(method, path, body, status, client=w.ed)


def _open(w, client=None):
    return [r for r in w.get("reviews", client)["items"] if r["kind"] == "definition"]


def _decide(w, rid, decision="approve", status=200, client=None):
    return w.call("POST", f"reviews/{rid}/resolve", {"decision": decision}, status, client=client)


def _measure(w, name="due"):
    return w.get(f"measures/{name}")


def test_without_the_setting_an_editor_changes_at_once(w):
    w.call("PATCH", "", {"settings": {"review_definitions": False}})
    assert "proposed" not in _ask(w, "PUT", "measures", {**w.due, "aggregate": "avg"})
    assert _measure(w)["aggregate"] == "avg" and _open(w) == []


def test_a_change_waits_shows_its_effect_and_is_made_on_approval(w):
    body = {**w.due, "conditions": [{"property": "status", "op": "eq", "value": "open"}]}
    said = _ask(w, "PUT", "measures", body)
    assert said["proposed"] and _measure(w)["result"]["value"] == 370, "nothing has changed yet"
    assert _ask(w, "PUT", "measures", body)["review_id"] == said["review_id"], "asking twice is one question"
    (task,) = _open(w)
    assert task["title"] == "Change metric Still to pay" and task["payload"]["by_email"] == "ed@example.test"
    assert task["payload"]["rows"] == [["Conditions", "", "status is open"]]
    seen = w.get(f"reviews/{task['id']}/effect")
    assert seen["measures"] == [{"title": "Still to pay", "before": "370", "after": "170", "groups_differ": False}]
    assert _measure(w)["result"]["value"] == 370, "looking changes nothing"
    _decide(w, task["id"], status=403, client=w.ed)
    assert _decide(w, task["id"])["applied"] is True
    assert _measure(w)["result"]["value"] == 170 and _open(w) == []
    assert w.get("ontology")["versions"][0]["actor"] == "ed@example.test", "the history names who asked"
    log = [a for a in w.get("audit")["items"] if a["action"] == "metric.saved"][0]
    assert log["detail"]["asked_by"] == "ed@example.test" and log["email"] != "ed@example.test"
    _decide(w, task["id"], status=409)


def test_what_could_never_be_made_is_refused_at_once(w):
    _ask(w, "PUT", "measures", {**w.due, "property": "nothing"}, 422)
    _ask(w, "DELETE", "measures/none", status=404)
    _ask(w, "PUT", f"ontology/types/{w.inv}/formulas", {"name": "x", "formula": "amount -"}, 422)
    _ask(w, "POST", f"ontology/types/{w.inv}/rename-property", {"property": "amount", "to": "paid"}, 409)
    assert _open(w) == []


def test_rejected_and_taken_back(w):
    first = _ask(w, "DELETE", "measures/due")["review_id"]
    assert w.get(f"reviews/{first}/effect")["measures"] == [{"title": "Still to pay", "before": "370", "after": None, "groups_differ": False}]
    assert _decide(w, first, "reject")["applied"] is False and _measure(w)
    again = _ask(w, "DELETE", "measures/due")["review_id"]
    assert again != first, "a rejected change can be asked for again"
    other = w.member("other@example.test", "editor")
    _decide(w, again, "reject", 403, client=other)
    _decide(w, again, "reject", client=w.ed)
    assert _open(w) == [] and _measure(w)
    w.c.get(f"/api/dg/workspaces/{w.ws}/reviews/{again}/effect").status_code == 409


def test_a_definition_that_changed_since_is_not_overwritten(w):
    rid = _ask(w, "PUT", "measures", {**w.due, "aggregate": "avg"})["review_id"]
    w.call("PUT", "measures", {**w.due, "title": "Owed"})
    assert "changed since" in w.get(f"reviews/{rid}/effect")["problem"]
    assert "changed since" in _decide(w, rid, status=409)["detail"]
    assert _measure(w)["title"] == "Owed" and len(_open(w)) == 1


def test_a_formula_and_a_name(w):
    formula = {"name": "balance", "formula": "amount - first(paid, 0)"}
    one = _ask(w, "PUT", f"ontology/types/{w.inv}/formulas", formula)["review_id"]
    seen = w.get(f"reviews/{one}/effect")
    assert [(e["title"], e["before"], e["after"]) for e in seen["examples"]] == [("I1", None, 60), ("I2", None, 0), ("I3", None, 70)]
    _decide(w, one)
    two = _ask(w, "PUT", f"ontology/types/{w.inv}/formulas", {**formula, "formula": "amount"})["review_id"]
    assert [(e["before"], e["after"]) for e in w.get(f"reviews/{two}/effect")["examples"]] == [(60, 100), (0, 200), (70, 70)]
    name = _ask(w, "POST", f"ontology/types/{w.inv}/rename-property", {"property": "amount", "to": "billed"})["review_id"]
    task = next(r for r in _open(w) if r["id"] == name)
    assert task["title"] == "Rename amount to billed of Invoice" and task["payload"]["rows"] == [["Property", "amount", "billed"]]
    seen = w.get(f"reviews/{name}/effect")
    assert seen["measures"] == [] and seen["notes"] == ["3 objects have this property.", "Also updated: balance, Still to pay."]
    _decide(w, name)
    assert _measure(w)["property"] == "billed" and _measure(w)["result"]["value"] == 370
    assert "changed since" in _decide(w, two, status=409)["detail"], "the formula now reads the new name"


def test_types_links_interfaces_and_mappings(w):
    onto = w.get("ontology")
    link = next(x for x in onto["link_types"] if x["source_type_id"] == w.inv)
    column = next(m for m in onto["mappings"] if m["source_column"] == "paid")
    asked = [
        _ask(w, "PATCH", f"ontology/types/{w.inv}", {"description": "What we billed"}),
        _ask(w, "PUT", f"ontology/links/{link['id']}/limit", {"one_source": True}),
        _ask(w, "PATCH", f"ontology/mappings/{column['id']}", {"property_name": "received"}),
        _ask(w, "PUT", "ontology/interfaces", {"name": "Owed", "properties": [{"name": "total", "type": "integer"}],
                                               "implementations": [{"object_type_id": w.inv, "properties": {"total": "amount"}}]})]
    titles = {r["id"]: r["title"] for r in _open(w)}
    assert [titles[a["review_id"]] for a in asked] == [
        "Change object type Invoice", f"Change link {link['name']}", "Change column paid", "Add interface Owed"]
    limit = next(r for r in _open(w) if r["id"] == asked[1]["review_id"])
    assert limit["payload"]["rows"] == [["At most one Invoice for each Customer", "No", "Yes"]]
    assert w.get(f"reviews/{asked[1]['review_id']}/effect")["notes"] == ["1 record already has more links than that."]
    for a in asked:
        _decide(w, a["review_id"])
    now = w.get("ontology")
    t = next(t for t in now["object_types"] if t["id"] == w.inv)
    assert t["description"] == "What we billed" and "received" in {p["name"] for p in t["properties"]}
    assert next(x for x in now["link_types"] if x["id"] == link["id"])["one_source"] and now["interfaces"][0]["name"] == "Owed"
    _ask(w, "POST", "domain-packs/tax/import", status=403)


def test_who_asked_must_still_be_an_editor(w):
    rid = _ask(w, "PUT", "measures", {**w.due, "aggregate": "avg"})["review_id"]
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "ed@example.test")
    w.call("DELETE", f"members/{uid}")
    assert "no longer an editor" in _decide(w, rid, status=409)["detail"]
    _decide(w, rid, "reject")


def test_the_effect_shows_nothing_hidden(w):
    formula = {"name": "margin", "formula": "amount - first(paid, 0)"}
    w.call("PUT", f"ontology/types/{w.inv}/formulas", formula)
    w.call("PUT", "measures", {**w.due, "name": "margins", "title": "All margins", "property": "margin"})
    rid = _ask(w, "PUT", f"ontology/types/{w.inv}/formulas", {**formula, "formula": "amount"})["review_id"]
    name = _ask(w, "POST", f"ontology/types/{w.inv}/rename-property", {"property": "paid", "to": "received"})["review_id"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "owner"})
    assert w.get(f"reviews/{rid}/effect")["measures"][0]["after"] == "370"
    for x in (rid, name):
        seen = w.get(f"reviews/{x}/effect", w.ed)
        assert not says("130", seen["measures"]) and all(e["before"] is None for e in seen["examples"])
    viewer = w.member("v@example.test", "viewer")
    assert viewer.get(f"/api/dg/workspaces/{w.ws}/reviews/{rid}/effect").status_code == 403
