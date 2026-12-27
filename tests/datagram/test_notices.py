"""Notes to people, and actions that read a property of a record the person chose."""
from __future__ import annotations

import pytest

from .test_actions import _mcp
from .test_creating_actions import w as _w

w = pytest.fixture(_w.__wrapped__ if hasattr(_w, "__wrapped__") else _w)


def _define(w, status=200, **over):
    return w.call("PUT", "action-types", {
        "name": "raise_limit", "title": "Raise the limit", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "limit", "type": "number"}],
        "edits": [{"op": "set_property", "property": "creditLimit", "parameter": "limit"}],
        "notify": [{"to": "owners", "message": "{record} may now owe {limit}, says {by}"}], **over}, status)


def _run(w, who=None, key="C1", status=200, name="raise_limit", **parameters):
    return w.call("POST", f"action-types/{name}/runs", {"object_id": w.ids[key], "parameters": parameters or {"limit": 9000}}, status, who)


def _notes(w, who=None):
    return w.call("GET", "notices", client=who)


def _resolve(w, decision="approve", who=None):
    task = next(t for t in w.get("reviews")["items"] if t["kind"] == "action_run")
    return w.call("POST", f"reviews/{task['id']}/resolve", {"decision": decision}, client=who)


# --------------------------------------------------------------------------- notes
def test_an_action_tells_the_people_it_names(w):
    editor, viewer = w.member("e@example.com", "editor"), w.member("v@example.com", "viewer")
    _define(w, notify=[{"to": "owners", "message": "{record} may now owe {limit}, says {by}"},
                       {"members": ["V@example.com"], "message": "Send {record} the new terms"}])
    _run(w, editor)
    mine = _notes(w)
    assert mine["unread"] == 1 and mine["items"][0]["text"] == "Asha Traders may now owe 9000, says e@example.com"
    assert mine["items"][0] | {"object_id": w.ids["C1"], "status": "applied", "read": False} == mine["items"][0]
    assert [n["text"] for n in _notes(w, viewer)["items"]] == ["Send Asha Traders the new terms"]
    assert _notes(w, editor)["items"] == []
    # The person who ran it is not told what they just did, unless they are named.
    _run(w, limit=8000)
    assert _notes(w)["unread"] == 1 and _notes(w, viewer)["unread"] == 2


def test_reading_a_note_is_each_persons_own(w):
    first, second = w.member("a@example.com", "viewer"), w.member("b@example.com", "viewer")
    _define(w, notify=[{"members": ["a@example.com", "b@example.com"], "message": "Look at {record}"}])
    _run(w)
    note = _notes(w, first)["items"][0]["id"]
    assert w.call("POST", "notices/read", {"ids": [note]}, client=second) == {"read": 0}
    assert w.call("POST", "notices/read", {"ids": [note]}, client=first) == {"read": 1}
    assert (_notes(w, first)["unread"], _notes(w, second)["unread"]) == (0, 1)
    assert w.call("POST", "notices/read", {}, client=second) == {"read": 1}


def test_a_request_is_told_to_those_who_approve_and_the_answer_to_the_one_who_asked(w):
    editor, other, viewer = w.member("e@example.com", "editor"), w.member("o@example.com", "editor"), w.member("v@example.com", "viewer")
    _define(w, requires_approval=True, notify=[{"to": "submitted_by", "message": "Done for {record}"}])
    _run(w, editor)
    _run(w, editor, key="C2")
    for who in (None, other):
        [note] = _notes(w, who)["items"]  # one note for two requests
        assert (note["count"], note["waits"], note["title"]) == (2, True, "To approve: Raise the limit: Asha Trader")
    assert _notes(w, editor)["items"] == _notes(w, viewer)["items"] == []
    _resolve(w)
    _resolve(w, "reject")
    assert _notes(w)["items"] == _notes(w, other)["items"] == []  # nothing waits any more
    told = {n["title"].split(":")[0] for n in _notes(w, editor)["items"]}
    assert told == {"Approved", "Rejected", "Raise the limit"}
    _define(w, requires_approval=True, required_role="owner")
    asked = _mcp(w)("datagram_submit_action", action="raise_limit", object_id=w.ids["C1"], parameters={"limit": 1}, rationale="They asked")
    assert "waiting" in str(asked), asked
    assert _notes(w)["items"][0]["text"].startswith("agent-7") and len(_notes(w, other)["items"]) == 1


def test_a_note_goes_when_its_reader_may_no_longer_see_what_it_tells(w):
    viewer = w.member("v@example.com", "viewer")
    _define(w, notify=[{"members": ["v@example.com"], "message": "Now {limit}"}])
    _run(w)
    assert _notes(w, viewer)["unread"] == 1
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "creditLimit", "visible_to": "owner"})
    assert _notes(w, viewer) == {"items": [], "unread": 0}


def test_one_action_on_many_objects_gives_one_note(w):
    owner = w.member("o@example.com", "owner")
    _define(w)
    body = {"explored": {"steps": [{"object_type_id": w.type_id, "conditions": []}]}, "parameters": {"limit": 1}}
    shown = w.call("POST", "explore/actions/raise_limit/plan", body)["shown"]
    n = w.call("POST", "explore/actions/raise_limit/runs", {**body, "shown": shown, "together": "abc-12345"})["objects"]
    [note] = _notes(w, owner)["items"]
    assert note["count"] == n > 1


@pytest.mark.parametrize("notify, why", [
    ({"to": "owners", "message": "Now {nothing}"}, "not an input"), ({"message": "Hello there"}, "say who to tell"),
    ({"members": ["x@example.com"], "message": "Hello there"}, "not a member")])
def test_a_message_that_cannot_work_is_refused(w, notify, why):
    assert why in str(_define(w, 422, notify=[notify])["detail"])


def test_a_definition_without_messages_is_stored_as_before(w):
    _define(w, notify=[])
    assert "notify" not in w.get("action-types")["items"][0]


# --------------------------------------------------------------------------- a property of a chosen record
def _same_limit(w, status=200, **over):
    return _define(w, status, **{
        "name": "same", "title": "Give the same limit", "notify": [],
        "parameters": [{"name": "like", "type": "object", "object_type_id": w.type_id}],
        "lookups": [{"name": "theirs", "label": "Their limit", "chosen": "like", "property": "creditLimit"}],
        "checks": [{"lookup": "theirs", "op": "lte", "value": 6000, "message": "That limit is too high to copy"}],
        "edits": [{"op": "set_property", "property": "creditLimit", "lookup": "theirs"}], **over})


def test_an_action_copies_and_checks_a_property_of_the_chosen_record(w):
    _define(w)
    _run(w, key="C2", limit=5500)
    _same_limit(w)
    look = {"object_id": w.ids["C1"], "parameters": {"like": w.ids["C2"]}}
    assert w.call("POST", "action-types/same/worked-out", look)["items"] == [{"name": "theirs", "label": "Their limit", "value": 5500, "written": True}]
    _run(w, name="same", like=w.ids["C2"])
    assert w.props("C1")["creditLimit"] == 5500
    _run(w, key="C2", limit=7000)
    assert _run(w, name="same", status=409, like=w.ids["C2"])["detail"] == "That limit is too high to copy"


def test_the_approver_agrees_to_the_value_that_was_shown(w):
    _define(w)
    _run(w, key="C2", limit=5500)
    _same_limit(w, requires_approval=True)
    _run(w, name="same", like=w.ids["C2"])
    task = next(t for t in w.get("reviews")["items"] if t["kind"] == "action_run")
    assert task["payload"]["worked_out"] == {"theirs": 5500}
    _run(w, key="C2", limit=5000)
    assert "not the same" in w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]


def test_a_hidden_property_cannot_be_copied(w):
    _same_limit(w)
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "creditLimit", "visible_to": "owner"})
    assert "hidden from some members" in _run(w, name="same", status=409, like=w.ids["C2"])["detail"]
    assert "hidden from some members" in _same_limit(w, 422)["detail"]


def test_a_new_record_can_take_values_from_a_chosen_one(w):
    """An invoice on its own that starts with the customer's city."""
    _define(w, name="bill", title="Add an invoice", object_type_id=w.inv, starts_from="nothing", notify=[{"to": "submitted_by", "message": "{record} is for {to}"}],
            parameters=[{"name": "number"}, {"name": "to", "type": "object", "object_type_id": w.type_id}],
            lookups=[{"name": "where", "type": "text", "chosen": "to", "property": "city"}],
            edits=[{"op": "create_object", "object_type_id": w.inv, "key": "number", "values": [{"property": "place", "lookup": "where"}]}])
    given = {"parameters": {"number": "I77", "to": w.ids["C1"]}}
    assert w.call("POST", "action-types/bill/worked-out", given)["items"][0]["value"] == w.props("C1")["city"]
    run = w.call("POST", "action-types/bill/runs", given)
    assert w.get(f"objects/{run['object_id']}")["object"]["properties"]["place"] == w.props("C1")["city"]
    assert _notes(w)["items"][0]["text"] == "I77 is for Asha Traders"


def test_what_the_action_reads_follows_a_rename_and_is_listed(w):
    _same_limit(w)
    how = [r["how"] for u in w.get(f"ontology/types/{w.type_id}/usage")["used_by"] for r in u["reads"]]
    assert any("reads it from a chosen record" in h for h in how)
    w.call("POST", f"ontology/types/{w.type_id}/rename-property", {"property": "creditLimit", "to": "limitNow"})
    assert w.get("action-types")["items"][0]["lookups"][0]["property"] == "limitNow"


@pytest.mark.parametrize("over", [
    {"parameters": [{"name": "like", "type": "object"}]}, {"parameters": [{"name": "like"}]},
    {"lookups": [{"name": "theirs", "chosen": "like"}]}, {"lookups": [{"name": "theirs", "chosen": "like", "property": "nothingLikeIt"}]},
    {"lookups": [{"name": "theirs", "chosen": "like", "property": "creditLimit", "query": "sq_1"}]}])
def test_a_lookup_that_cannot_work_is_refused(w, over):
    _same_limit(w, 422, **over)
