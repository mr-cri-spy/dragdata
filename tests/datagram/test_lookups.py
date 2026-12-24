"""Saved queries inside an action: checked and written values, nothing hidden told, and only an owner decides."""
from __future__ import annotations

import pytest

from .test_actions import _mcp
from .test_saved_sql import _list, _rename, _save
from .test_sql import w as _w  # noqa: F401

OWED = ("SELECT sum(i.balance) + :more FROM Invoice i JOIN Invoice_to_Customer l ON l.from_id = i._id WHERE l.to_id = :customer")
FILL = [{"name": "customer", "special": "object_id"}, {"name": "more", "parameter": "more"}]


@pytest.fixture
def w(_w):  # noqa: F811
    _w.ids = {o["key"].upper(): o["id"] for o in _w.get("objects?size=50")["items"]}
    _w.q = _save(_w, "Owed with more", OWED, inputs=[{"name": "more", "type": "number"}])["id"]
    return _w


def _action(w, status=200, client=None, **over):
    body = {"name": "sell", "title": "Sell on credit", "object_type_id": w.cust, "requires_approval": False,
            "parameters": [{"name": "more", "label": "Amount", "type": "number", "required": False}],
            "lookups": [{"name": "owes", "label": "Owes then", "query": w.q, "inputs": FILL}],
            "checks": [{"lookup": "owes", "op": "lte", "value": 100, "message": "That is over the limit"}],
            "edits": [{"op": "set_property", "property": "exposure", "lookup": "owes"}, {"op": "set_property", "property": "seen", "value": "yes"}], **over}
    return w.call("PUT", "action-types", body, status, client)


def _run(w, key="C1", status=200, client=None, more=10, **over):
    return w.call("POST", "action-types/sell/runs", {"object_id": w.ids[key], "parameters": {} if more is None else {"more": more}, **over}, status, client)


def _look(w, key="C1", more=10, status=200, client=None):
    return w.call("POST", "action-types/sell/worked-out", {"object_id": w.ids[key], "parameters": {"more": more}}, status, client)


def _props(w, key="C1"):
    return w.get(f"objects/{w.ids[key]}")["object"]["properties"]


def test_a_value_is_looked_up_checked_and_written(w):
    _action(w)
    assert _look(w) == {"items": [{"name": "owes", "label": "Owes then", "value": 70.1, "written": True}], "refused": None}
    assert _look(w, more=50)["refused"] == "That is over the limit" and "exposure" not in _props(w)
    assert _run(w, status=409, more=50)["detail"] == "That is over the limit"
    assert "not the same" in _run(w, status=409, worked_out={"owes": 60})["detail"]
    run = _run(w, worked_out={"owes": 70.1})
    assert (_props(w)["exposure"], _props(w)["seen"]) == (70.1, "yes")
    assert {t["name"]: t for t in w.get("ontology")["object_types"]}["Customer"]["properties"][-2]["type"] == "decimal"
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert not _props(w).get("exposure")
    # Blank: the check does not pass, as for any other blank value, and without the check nothing is written.
    assert _run(w, status=409, more=None)["detail"] == "That is over the limit"
    _action(w, checks=[])
    _run(w, more=None)
    assert not _props(w).get("exposure") and _props(w)["seen"] == "yes"


def test_the_one_who_approves_agrees_to_the_value_that_is_shown(w):
    e = w.member("e@example.com", "editor")
    _action(w, requires_approval=True)
    first, second = _run(w, client=e), _run(w, "C2", client=e, more=5)
    task = next(t for t in w.get("reviews")["items"] if t["id"] == first["review_task_id"])
    assert task["payload"]["worked_out"] == {"owes": 70.1} and task["payload"]["labels"] == {"owes": "Owes then"}
    invoice = next(o["id"] for o in w.get("objects?size=50")["items"] if o["key"].upper() == "I1")
    w.call("POST", f"objects/{invoice}/properties", {"property": "amount", "value": 101})
    assert "not the same" in w.call("POST", f"reviews/{first['review_task_id']}/resolve", {"decision": "approve"}, 409)["detail"]
    w.call("POST", f"reviews/{second['review_task_id']}/resolve", {"decision": "approve"})
    assert _props(w, "C2")["exposure"] == 80


def test_an_agent_can_ask_for_it(w):
    _action(w)
    call = _mcp(w)
    listed, _ = call("datagram_actions")
    assert listed["actions"][0]["looks_up"] == ["Owes then"]
    got, failed = call("datagram_submit_action", action="sell", object_id=w.ids["C1"], parameters={"more": 1}, rationale="A new order came in.")
    assert not failed and got["status"] == "waiting"
    assert call("datagram_submit_action", action="sell", object_id=w.ids["C1"], parameters={"more": 99}, rationale="A new order came in.") == ('{"error": "That is over the limit"}', True)


@pytest.mark.parametrize("over, why", [
    ({"lookups": []}, "unknown lookup"),
    ({"checks": [], "edits": [{"op": "set_property", "property": "seen", "value": "yes"}]}, "nothing uses"),
    ({"lookups": [{"name": "more", "query": "x"}]}, "name of its own"),
    ({"lookups": [{"name": "owes", "query": "sq_none"}]}, "is gone"),
    ({"lookups": [{"name": "owes", "query": None, "inputs": [*FILL, {"name": "x", "value": 1}]}]}, "no input x"),
    ({"lookups": [{"name": "owes", "query": None, "inputs": FILL[:1]}]}, "what fills in more"),
    ({"lookups": [{"name": "owes", "query": None, "inputs": [FILL[0], {"name": "more", "property": "nothing"}]}]}, "not a property"),
    ({"lookups": [{"name": "owes", "query": None, "inputs": [FILL[0], {"name": "more", "value": "much"}]}]}, "a number"),
    ({"lookups": [{"name": "owes", "query": None, "inputs": [FILL[0], {"name": "more", "parameter": "less"}]}]}, "unknown parameter"),
])
def test_a_definition_that_cannot_work_is_refused(w, over, why):
    for k in over.get("lookups", ()):
        k["query"] = k["query"] or w.q
    assert why in str(_action(w, 422 if why != "is gone" else 409, **over)["detail"])


def test_what_is_not_one_value_is_refused(w):
    _save(w, "Two", "SELECT invoiceId, amount FROM Invoice")
    many = _save(w, "Many", "SELECT status FROM Invoice LIMIT :n")["id"]
    two = next(s["id"] for s in w.get("sql/saved")["items"] if s["name"] == "Two")
    assert "2 columns" in _action(w, 422, lookups=[{"name": "owes", "query": two}])["detail"]
    for n, why in ((3, "gave more"), (1, "should be a number")):
        _save(w, "Many", "SELECT status FROM Invoice LIMIT :n", replaces=_list(w)["Many"]["version"], inputs=[{"name": "n", "type": "number"}])
        _action(w, lookups=[{"name": "owes", "query": many, "inputs": [{"name": "n", "value": n}]}])
        assert why in _run(w, status=409)["detail"]


def test_only_an_owner_changes_a_query_that_an_action_uses(w):
    e = w.member("e@example.com", "editor")
    _save(w, "Owed with more", OWED, client=e, replaces=_list(w)["Owed with more"]["version"], inputs=[{"name": "more", "type": "number"}])
    _action(w)
    assert "only an owner" in _save(w, "owed with more", "SELECT 0", 403, e, replaces=_list(w)["Owed with more"]["version"])["detail"]
    assert "only an owner" in w.call("DELETE", f"sql/saved/{w.q}", None, 403, e)["detail"]
    w.call("DELETE", f"sql/saved/{w.q}")
    assert "is gone" in _run(w, status=409)["detail"] and "is gone" in _look(w, status=409)["detail"]


def test_nothing_hidden_is_looked_up_or_told_later(w):
    v, e = w.member("v@example.com", "viewer"), w.member("e@example.com", "editor")
    _action(w)
    _run(w, client=e)
    assert [r["action_name"] for r in w.get("action-runs", v)["items"]] == ["sell"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "editor"})  # behind the formula balance
    assert w.get("action-runs", v)["items"] == [] and len(w.get("action-runs", e)["items"]) == 1
    # Not for an editor or an owner either: what it finds would be written where viewers read it.
    for client in (None, e):
        assert "hidden from some" in _run(w, status=409, client=client)["detail"] and "hidden from some" in _look(w, status=409, client=client)["detail"]
    assert "hidden from some" in _action(w, 409)["detail"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "viewer"})
    _action(w, lookups=[{"name": "owes", "query": w.q, "inputs": [FILL[0], {"name": "more", "property": "phone"}]}], checks=[])
    w.call("PUT", f"ontology/types/{w.cust}/visibility", {"property": "phone", "visible_to": "editor"})
    assert w.get("action-types", v)["items"] == [] and "hidden from some" in _run(w, status=409, client=e)["detail"]


def test_names_are_followed_and_shown_as_used(w):
    _action(w, lookups=[{"name": "owes", "query": w.q, "inputs": [FILL[0], {"name": "more", "property": "phone"}]}], checks=[])
    assert "Sell on credit" in _rename(w, w.cust, "phone", "mobile")
    assert w.get("action-types")["items"][0]["lookups"][0]["inputs"][1]["property"] == "mobile"
    _run(w)
    assert _props(w)["exposure"] == 5550184381.1
    used = {u["title"]: [r["how"] for r in u["reads"]] for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"]}
    assert "reads it with a saved query" in used["Sell on credit"]


def test_it_runs_on_one_object_at_a_time(w):
    _action(w)
    body = {"explored": {"steps": [{"object_type_id": w.cust}]}, "parameters": {"more": 1}}
    assert "one object at a time" in w.call("POST", "explore/actions/sell/plan", body, 422)["detail"]
    w.call("PUT", "measures", {"kind": "rule", "name": "pune", "title": "In Pune", "object_type_id": w.cust,
                               "conditions": [{"property": "city", "op": "eq", "value": "Pune"}]})
    assert "a person or an agent" in w.call("POST", "automations/preview", {"rule": "pune", "action": "sell", "parameters": {"more": 1}}, 422)["detail"]


def test_an_action_without_a_lookup_is_stored_as_before(w):
    _action(w, lookups=[], checks=[], edits=[{"op": "set_property", "property": "seen", "value": "yes"}])
    d = w.get("action-types")["items"][0]
    assert "lookups" not in d and "lookup" not in d["edits"][0]
