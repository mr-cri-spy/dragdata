"""One action on everything Explore found: a plan first, all or nothing, one approval and one undo."""
from __future__ import annotations

import pytest

from .test_actions import Client

ROWS = b"invoice_id,amount,status,secret\nI1,100,open,a\nI2,200,open,b\nI3,70,paid,c\nI4,5,open,d\n"


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", ROWS)])
    c.inv = next(t["id"] for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    c.ids = {o["title"]: o["id"] for o in c.get(f"objects?type_id={c.inv}&size=50")["items"]}
    _define(c)
    return c


def _define(w, **over):
    w.call("PUT", "action-types", {
        "name": "hold", "title": "Put on hold", "object_type_id": w.inv, "requires_approval": False,
        "parameters": [{"name": "state", "type": "text"}, {"name": "why", "type": "text", "required": False}],
        "checks": [{"property": "amount", "op": "gte", "value": 10, "message": "Small ones are not held"}],
        "edits": [{"op": "set_property", "property": "status", "parameter": "state"}, {"op": "set_property", "property": "reason", "parameter": "why"}],
        **over})


def _body(w, *conditions, **over):
    return {"explored": {"steps": [{"object_type_id": w.inv, "conditions": [*conditions]}]}, "parameters": {"state": "held"}, **over}


def _plan(w, body, status=200, client=None):
    return w.call("POST", "explore/actions/hold/plan", body, status, client)


def _run(w, body, status=200, client=None, **over):
    return w.call("POST", "explore/actions/hold/runs", {**body, "shown": _plan(w, body)["shown"], "together": "group-0001", **over}, status, client)


def _status(w):
    return [w.get(f"objects/{w.ids[k]}")["object"]["properties"]["status"] for k in ("I1", "I2", "I3", "I4")]


OPEN = {"property": "status", "op": "eq", "value": "open"}


def test_plan_run_and_undo_all(w):
    body = _body(w, OPEN)
    p = _plan(w, body)
    assert (p["total"], [x["title"] for x in p["will"]], p["sets"]) == (3, ["I1", "I2"], [{"property": "status", "value": "held"}])
    assert [(x["title"], x["why"]) for x in p["skipped"]] == [("I4", "Small ones are not held")] and p["will"][0]["now"] == ["open"]
    assert _status(w) == ["open", "open", "paid", "open"]  # a plan changes nothing
    done = w.call("POST", "explore/actions/hold/runs", {**body, "shown": p["shown"], "together": "group-0001"})
    assert done == {"objects": 2, "waiting": False, "repeated": False} and _status(w) == ["held", "held", "paid", "open"]
    # The same request again, as after a lost connection, does nothing twice.
    again = w.call("POST", "explore/actions/hold/runs", {**body, "shown": p["shown"], "together": "group-0001"})
    assert again == {"objects": 2, "waiting": False, "repeated": True}
    runs = w.get("action-runs")["items"]
    assert [(r["together"], r["status"]) for r in runs] == [("group-0001", "applied")] * 2
    # One undone by itself does not stand in the way of the rest.
    w.call("POST", f"action-runs/{runs[0]['id']}/undo")
    assert w.call("POST", "action-runs/undo", {"together": "group-0001"}) == {"objects": 1}
    assert _status(w) == ["open", "open", "paid", "open"]
    assert "any more" in w.call("POST", "action-runs/undo", {"together": "group-0001"}, 409)["detail"]


def test_only_the_part_that_is_listed_is_changed(w):
    large = {"object_type_id": w.inv, "conditions": [{"property": "amount", "op": "gte", "value": 150}]}
    body = _body(w, OPEN)
    body["explored"] |= {"against": [large], "keep": "here"}  # open, and not among the large ones
    assert [x["title"] for x in _plan(w, body)["will"]] == ["I1"]
    whole = _plan(w, _body(w, OPEN))["shown"]
    _run(w, body, 409, shown=whole)
    _run(w, body)
    assert _status(w) == ["held", "open", "paid", "open"]


def test_what_was_not_shown_is_not_changed(w):
    body = _body(w, OPEN)
    shown = _plan(w, body)["shown"]
    for key, prop, value in (("I3", "status", "open"), ("I1", "status", "disputed")):  # one more fits, or one is no longer the same
        run = w.call("POST", f"objects/{w.ids[key]}/properties", {"property": prop, "value": value})["run_id"]
        assert "shown" in _run(w, body, 409, shown=shown)["detail"]
        w.call("POST", f"action-runs/{run}/undo")
    assert "shown" in _run(w, {**body, "parameters": {"state": "lost"}}, 409, shown=shown)["detail"]
    _define(w, title="Put on hold now")
    assert "shown" in _run(w, body, 409, shown=shown)["detail"]
    assert _status(w) == ["open", "open", "paid", "open"]
    assert "None" in _run(w, _body(w, {"property": "status", "op": "eq", "value": "no such"}), 409)["detail"]


def test_objects_that_already_have_the_values_are_left_out(w):
    p = _plan(w, _body(w, parameters={"state": "paid"}))
    assert {x["title"]: x["why"] for x in p["skipped"]} == {"I3": "It already has these values", "I4": "Small ones are not held"}


def test_one_approval_for_all_of_them(w):
    _define(w, requires_approval=True)
    ed = w.member("ed@example.com", "editor")
    assert _run(w, _body(w, OPEN, note="Month end"), client=ed) == {"objects": 2, "waiting": True, "repeated": False}
    [task] = [r for r in w.get("reviews")["items"] if r["kind"] == "action_run"]
    assert task["title"] == "Put on hold: 2 objects" and {o["title"] for o in task["objects"]} == {"I1", "I2"}
    assert w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 403, ed)["detail"].endswith("Someone else must approve an action you submitted")
    # One of them no longer passes the check: nothing is applied, and the request stays open.
    run = w.call("POST", f"objects/{w.ids['I2']}/properties", {"property": "amount", "value": 1})["run_id"]
    said = w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]
    assert "because of I2: Small ones" in said and _status(w) == ["open", "open", "paid", "open"]
    w.call("POST", f"action-runs/{run}/undo")
    assert w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})["objects"] == 2
    assert _status(w) == ["held", "held", "paid", "open"]
    assert w.call("POST", "action-runs/undo", {"together": "group-0001"}, client=ed) == {"objects": 2}


def test_rejecting_rejects_all(w):
    _define(w, requires_approval=True)
    _run(w, _body(w, OPEN))
    [task] = [r for r in w.get("reviews")["items"] if r["kind"] == "action_run"]
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "reject"})
    assert {r["status"] for r in w.get("action-runs")["items"]} == {"rejected"} and _status(w) == ["open", "open", "paid", "open"]


def test_undo_is_all_or_nothing(w):
    _run(w, _body(w, OPEN))
    w.call("POST", f"objects/{w.ids['I2']}/properties", {"property": "status", "value": "disputed"})
    assert "because of I2" in w.call("POST", "action-runs/undo", {"together": "group-0001"}, 409)["detail"]
    assert _status(w) == ["held", "disputed", "paid", "open"]


def test_who_may_and_what_works(w, monkeypatch):
    v, ed = w.member("v@example.com", "viewer"), w.member("ed@example.com", "editor")
    _plan(w, _body(w), 403, v)
    w.call("POST", "action-runs/undo", {"together": "group-0001"}, 403, v)
    # Hidden from editors: neither a filter by it nor an action on it.
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "secret", "visible_to": "owner"})
    _plan(w, _body(w, {"property": "secret", "op": "eq", "value": "a"}), 403, ed)
    assert _plan(w, _body(w, OPEN), client=ed)["total"] == 3
    _run(w, _body(w, OPEN))
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "status", "visible_to": "owner"})
    _plan(w, _body(w), 403, ed)
    w.call("POST", "action-runs/undo", {"together": "group-0001"}, 403, ed)
    assert _status(w)[0] == "held"
    assert "different request" in w.call("POST", "explore/actions/hold/runs", {
        **_body(w), "shown": "0" * 64, "together": "group-0001"}, 409, w.member("ed2@example.com", "editor"))["detail"]
    _define(w, required_role="owner")
    _plan(w, _body(w), 403, ed)
    _define(w, edits=[{"op": "set_property", "property": "status", "parameter": "state"}, {"op": "create_object", "new_type": "Follow up", "link_name": "about", "values": [{"property": "subject", "value": "x"}]}])
    assert "one object at a time" in _plan(w, _body(w), 422)["detail"]
    _define(w)
    monkeypatch.setattr("dragdata.datagram.many.MAX_MANY", 3)
    assert "Add a filter" in _plan(w, _body(w), 422)["detail"]
    w.call("POST", "explore/actions/nope/plan", _body(w), 404)
