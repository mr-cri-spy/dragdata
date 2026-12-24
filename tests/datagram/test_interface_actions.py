"""Actions on an interface: one definition, each type's own properties, and nothing hidden let through."""
from __future__ import annotations

import pytest

from dragdata.datagram import automations as AU

from .test_actions import _mcp
from .test_interfaces import _party, w  # noqa: F401

ACTION = {"name": "set_phone", "title": "Correct the phone", "requires_approval": False,
          "parameters": [{"name": "phone", "type": "text"}],
          "checks": [{"property": "city", "op": "is_set", "message": "Fill in the city first"}],
          "edits": [{"op": "set_property", "property": "phone", "parameter": "phone"}]}


@pytest.fixture
def p(w):  # noqa: F811
    w.body = _party(w)
    w.party = w.call("PUT", "ontology/interfaces", w.body)["id"]
    w.maps = {i["object_type_id"]: i["properties"] for i in w.body["implementations"]}
    w.ids = {o["key"].upper(): o["id"] for o in w.get("objects?size=50")["items"]}
    w.phone = w.maps[w.types["Supplier"]["id"]]["phone"]
    w.city = w.maps[w.types["Supplier"]["id"]]["city"]
    _save(w)
    return w


def _save(p, status=200, **over):
    return p.call("PUT", "action-types", {**ACTION, "object_type_id": p.party, **over}, status)


def _run(p, key, phone="99", status=200, client=None, action="set_phone"):
    return p.call("POST", f"action-types/{action}/runs", {"object_id": p.ids[key], "parameters": {"phone": phone}}, status, client)


def _tasks(p, client=None):
    return [r for r in p.get("reviews", client)["items"] if r["kind"] == "action_run"]


def test_one_action_changes_each_types_own_property_and_can_be_undone(p):
    assert p.phone != "phone"  # else this proves nothing
    a, = p.get("action-types")["items"]
    assert a["object_type"] == "Party" and set(a["applies_to_names"]) == {"Customer", "Supplier"}
    assert [x["name"] for x in p.get(f"action-types?object_type_id={p.types['Supplier']['id']}")["items"]] == ["set_phone"]
    before = p.props("S1")
    run = _run(p, "S1")
    assert run["effects"][0]["property"] == p.phone
    assert p.props("S1") == {**before, p.phone: "99"}  # and no stray "phone"
    _run(p, "C1", "88")
    assert p.props("C1")["phone"] == "88"
    p.call("POST", f"action-runs/{run['id']}/undo")
    assert p.props("S1") == before


def test_checks_read_the_types_own_property(p):
    assert _run(p, "S2", status=409)["detail"] == "Fill in the city first"


def test_only_shared_properties_can_be_named_and_every_type_must_say_which_is_its_own(p):
    new = [{"op": "set_property", "property": "rating", "value": "A"}]
    assert "Add it to the interface first" in _save(p, 422, edits=new)["detail"]
    assert "not a property of Party" in _save(p, 422, checks=[{"property": "gst", "op": "is_set", "message": "needs gst"}])["detail"]
    supplier = p.types["Supplier"]["id"]
    for i in p.body["implementations"]:
        if i["object_type_id"] == supplier:
            i["properties"] = {k: v for k, v in i["properties"].items() if k != "city"}
    p.call("PUT", "ontology/interfaces", p.body)
    a, = p.get("action-types")["items"]
    assert a["applies_to_names"] == ["Customer"] and a["left_out"] == ["Supplier does not say which property is its city"]
    assert "does not say which property is its city" in _run(p, "S1", status=422)["detail"]
    _run(p, "C1")


def test_an_identity_key_is_never_set_through_an_interface(p):
    t = p.types["Supplier"]
    p.body["properties"].append({"name": "code"})
    for i in p.body["implementations"]:
        i["properties"]["code"] = t["key_property"] if i["object_type_id"] == t["id"] else "city"
    p.call("PUT", "ontology/interfaces", p.body)
    _save(p, name="set_code", checks=[], edits=[{"op": "set_property", "property": "code", "parameter": "phone"}])
    assert "identifies each Supplier" in _run(p, "S1", status=422, action="set_code")["detail"]


def test_an_interface_in_use_cannot_lose_what_the_action_needs(p):
    assert "Correct the phone" in p.call("DELETE", "ontology/interfaces/Party", status=409)["detail"]
    less = {**p.body, "properties": [{"name": "name"}, {"name": "city"}], "implementations": [
        {**i, "properties": {k: v for k, v in i["properties"].items() if k != "phone"}} for i in p.body["implementations"]]}
    assert "uses phone" in p.call("PUT", "ontology/interfaces", less, 409)["detail"]
    p.call("DELETE", f"action-types/{p.get('action-types')['items'][0]['id']}")
    p.call("DELETE", "ontology/interfaces/Party")


def test_approval_shows_the_real_property_and_stops_if_the_interface_now_means_another(p):
    _save(p, requires_approval=True)
    _run(p, "S1")
    task, = _tasks(p)
    assert task["payload"]["edits"] == [{"op": "set_property", "property": p.phone, "parameter": "phone"}]
    for i in p.body["implementations"]:
        if i["object_type_id"] == p.types["Supplier"]["id"]:
            i["properties"].update(phone=p.city)
    p.call("PUT", "ontology/interfaces", p.body)
    before = p.props("S1")
    assert "would now change another property" in p.call(
        "POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]
    assert p.props("S1") == before
    p.call("POST", f"reviews/{task['id']}/resolve", {"decision": "reject"})
    _run(p, "C1")
    task = next(t for t in _tasks(p) if t["status"] == "open")
    p.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert p.props("C1")["phone"] == "99"


@pytest.mark.parametrize("hidden", ["phone", "city"])  # what it sets, and what it only checks
def test_a_property_hidden_on_one_type_stays_hidden_through_the_shared_name(p, hidden):
    editor = p.member("ed@example.com", "editor")
    _save(p, requires_approval=True)
    _run(p, "S1"), _run(p, "C1")
    supplier = p.types["Supplier"]["id"]
    p.call("PUT", f"ontology/types/{supplier}/visibility", {"property": getattr(p, hidden), "visible_to": "owner"})
    assert "hidden from you" in _run(p, "S1", client=editor, status=403)["detail"]
    _run(p, "C1", "77", client=editor)
    assert {t["payload"]["object_id"] for t in _tasks(p, editor)} == {p.ids["C1"]}
    assert {r["object_id"] for r in p.get("action-runs", editor)["items"]} == {p.ids["C1"]}
    assert len(_tasks(p)) == 3  # the owner still sees all
    # Once the interface is gone nobody can tell what the action read, so it stays closed.
    p.call("DELETE", f"action-types/{p.get('action-types')['items'][0]['id']}")
    p.call("DELETE", "ontology/interfaces/Party")
    assert {r["object_id"] for r in p.get("action-runs", editor)["items"]} == {p.ids["C1"]}


def test_an_agent_sees_the_types_and_a_person_approves(p):
    agent = _mcp(p)
    listed = agent("datagram_actions", type="Supplier")[0]["actions"]
    assert [(a["name"], a["object_type"], sorted(a["object_types"])) for a in listed] == [
        ("set_phone", "Party", ["Customer", "Supplier"])]
    assert agent("datagram_actions", type="Party")[0]["actions"] == listed
    assert agent("datagram_actions", type="Invoice")[0]["actions"] == []
    out, failed = agent("datagram_submit_action", action="set_phone", object_id=p.ids["S1"], parameters={"phone": "55"},
                        rationale="The supplier wrote to say so")
    assert not failed, out
    p.call("POST", f"reviews/{out['review_task_id']}/resolve", {"decision": "approve"})
    assert p.props("S1")[p.phone] == "55"


def test_a_rule_about_the_interface_asks_for_it_on_every_type(p):
    p.call("PUT", "measures", {"kind": "rule", "name": "in_pune", "title": "In Pune", "object_type_id": p.party,
                               "conditions": [{"property": "city", "op": "eq", "value": "Pune"}]})
    body = {"rule": "in_pune", "action": "set_phone", "parameters": {"phone": "66"}}
    assert p.call("POST", "automations/preview", body)["matching"] == 2
    p.call("POST", "automations", body)
    assert AU.check_one(p.dg.rt.engine)
    assert {t["payload"]["object_id"] for t in _tasks(p)} == {p.ids["C1"], p.ids["S1"]}
    # A rule about one of the types asks for that type only.
    p.call("PUT", "measures", {"kind": "rule", "name": "with_city", "title": "Suppliers", "object_type_id": p.types["Supplier"]["id"],
                               "conditions": [{"property": p.city, "op": "is_set"}]})
    assert p.call("POST", "automations/preview", {**body, "rule": "with_city"})["matching"] == 1
    p.call("PUT", f"ontology/types/{p.types['Supplier']['id']}/visibility", {"property": p.phone, "visible_to": "owner"})
    assert "viewers cannot see" in p.call("POST", "automations/preview", body, 403)["detail"]


def test_a_linked_object_can_be_any_type_of_the_interface(p):
    _save(p, name="refer", checks=[], parameters=[{"name": "by", "type": "object", "object_type_id": p.party}],
          edits=[{"op": "add_link", "name": "referred by", "parameter": "by"}])
    p.call("POST", "action-types/refer/runs", {"object_id": p.ids["C1"], "parameters": {"by": p.ids["S1"]}})
    p.call("POST", "action-types/refer/runs", {"object_id": p.ids["S2"], "parameters": {"by": p.ids["C2"]}})
