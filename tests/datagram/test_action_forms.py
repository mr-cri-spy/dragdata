"""The form of an action: what an input starts with, when it is asked for, which records can be chosen, and checks that
have alternatives, compare two inputs, or are about who asks."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import actions as AX
from dragdata.datagram import conditions as C
from dragdata.datagram import db as T

from .test_actions import Client, _mcp

INVOICES = b"invoice_id,customer_id,amount,status\nI1,C1,100,open\nI2,C2,200,paid\nI3,C1,300,open\n"


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", INVOICES)])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    c.inv = next(t["id"] for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    return c


def _save(w, status=200, **over):
    return w.call("PUT", "action-types", {
        "name": "move", "title": "Move a customer", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "city", "start": {"property": "city"}},
                       {"name": "why", "type": "choice", "choices": ["asked", "other"], "start": {"value": "asked"}},
                       {"name": "reason", "asked_if": [{"parameter": "why", "op": "eq", "value": "other"}]}],
        "edits": [{"op": "set_property", "property": "city", "parameter": "city"},
                  {"op": "set_property", "property": "moveReason", "parameter": "reason"}], **over}, status)


def _run(w, status=200, key="C1", client=None, **parameters):
    return w.call("POST", "action-types/move/runs", {"object_id": w.ids[key], "parameters": parameters}, status, client)


def _form(w, key="C1", client=None, **parameters):
    return w.call("POST", "action-types/move/form", {"object_id": key and w.ids[key], "parameters": parameters}, 200, client)


def _choices(w, status=200, client=None, q="", key="C1", **parameters):
    return w.call("POST", "action-types/move/choices", {
        "object_id": w.ids[key], "parameters": parameters, "parameter": "invoice", "q": q}, status, client)


def _asks_invoice(w, *only, **over):
    return {"parameters": [{"name": "least", "type": "number", "required": False},
                           {"name": "invoice", "type": "object", "object_type_id": w.inv, "only": list(only)}],
            "edits": [{"op": "add_link", "name": "worst invoice", "parameter": "invoice"}], **over}


OPEN = {"property": "status", "op": "eq", "value": "open"}


# ------------------------------------------------------------------ starting values
def test_an_input_starts_with_what_the_record_holds(w):
    _save(w)
    got = _form(w)
    assert got["start"] == {"city": w.props("C1")["city"], "why": "asked"}
    assert _form(w, "C2")["start"]["city"] == w.props("C2")["city"]


def test_today_and_who_runs_it(w):
    _save(w, parameters=[{"name": "on", "type": "date", "start": {"special": "today"}}, {"name": "by", "start": {"special": "submitted_by"}}],
          edits=[{"op": "set_property", "property": "seenOn", "parameter": "on"}, {"op": "set_property", "property": "seenBy", "parameter": "by"}])
    got = _form(w)["start"]
    assert got["on"] == T.now().date().isoformat() and "@" in got["by"]


def test_a_start_that_the_input_cannot_hold_is_blank(w):
    _save(w, parameters=[{"name": "city", "type": "number", "start": {"property": "city"}}],
          edits=[{"op": "set_property", "property": "rank", "parameter": "city"}])
    assert _form(w)["start"] == {}


def test_a_request_without_the_input_is_not_given_the_start(w):
    """What the person did not see is never filled in for them."""
    _save(w)
    assert "city is required" in _run(w, 422, why="asked")["detail"]


@pytest.mark.parametrize("p, says", [
    ({"name": "extra", "type": "number", "start": {"value": "many"}}, "must be a number"),
    ({"name": "extra", "type": "choice", "choices": ["a"], "start": {"value": "b"}}, "must be one of"),
    ({"name": "extra", "type": "number", "start": {"special": "today"}}, "cannot start with that"),
    ({"name": "extra", "type": "object", "start": {"value": "obj_1"}}, "cannot start with a value"),
    ({"name": "extra", "start": {"value": "a", "property": "city"}}, "exactly one"),
    ({"name": "extra", "start": {"property": "nowhere"}}, "not a property"),
    ({"name": "extra", "asked_if": [{"parameter": "later", "op": "is_set"}]}, "above it"),
    ({"name": "extra", "asked_if": [{"parameter": "extra", "op": "is_set"}]}, "above it"),
    ({"name": "extra", "only": [{"property": "status", "op": "eq", "value": "open"}]}, "which records fit"),
])
def test_a_form_that_cannot_work_is_refused(w, p, says):
    r = _save(w, 422, parameters=[p, {"name": "later"}], edits=[{"op": "delete_object"}])
    assert says in str(r["detail"])


# ------------------------------------------------------------------ asked only when it matters
def test_an_input_is_asked_only_when_it_matters(w):
    _save(w)
    assert _form(w, why="asked")["asked"] == ["city", "why"]
    assert _form(w, why="other")["asked"] == ["city", "why", "reason"]
    assert "reason is required" in _run(w, 422, city="Goa", why="other")["detail"]
    assert "not asked for" in _run(w, 409, city="Goa", why="asked", reason="cheaper")["detail"]
    _run(w, city="Goa", why="asked")
    assert "moveReason" not in w.props("C1")
    _run(w, city="Pune", why="other", reason="cheaper")
    assert w.props("C1")["moveReason"] == "cheaper"


def test_what_is_not_asked_counts_as_blank_for_the_next(w):
    _save(w, parameters=[{"name": "aa", "required": False}, {"name": "bb", "required": False, "asked_if": [{"parameter": "aa", "op": "is_set"}]},
                         {"name": "cc", "required": False, "asked_if": [{"parameter": "bb", "op": "is_set"}]}],
          edits=[{"op": "set_property", "property": "city", "parameter": "cc"}])
    assert _form(w, bb="left over")["asked"] == ["aa"]
    assert _form(w, aa="1", bb="2")["asked"] == ["aa", "bb", "cc"]


def test_it_can_depend_on_the_record_and_on_who_asks(w):
    _save(w, parameters=[{"name": "city"}, {"name": "reason", "asked_if": [{"person": "role", "op": "eq", "value": "editor"},
                                                                          {"property": "city", "op": "eq", "value": "pune"}]}],
          edits=[{"op": "set_property", "property": "city", "parameter": "city"}])
    editor = w.member("ed@example.com", "editor")
    pune = next(k for k in ("C1", "C2", "C3") if str(w.props(k)["city"]).lower() == "pune")
    other = next(k for k in ("C1", "C2", "C3") if str(w.props(k)["city"]).lower() != "pune")
    assert _form(w, pune)["asked"] == ["city"]
    assert _form(w, pune, editor)["asked"] == ["city", "reason"]
    assert _form(w, other, editor)["asked"] == ["city"]
    assert "reason is required" in _run(w, 422, pune, editor, city="Goa")["detail"]


def test_approval_asks_again(w):
    """The record changed while the request waited, so another input is needed by now."""
    _save(w, requires_approval=True, parameters=[{"name": "city"}, {"name": "reason", "asked_if": [{"property": "city", "op": "eq", "value": "Goa"}]}],
          edits=[{"op": "set_property", "property": "city", "parameter": "city"}])
    run = _run(w, city="Delhi")
    w.call("POST", f"objects/{w.ids['C1']}/properties", {"property": "city", "value": "Goa", "note": ""})
    assert "reason is required" in w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, 422)["detail"]


# ------------------------------------------------------------------ which records can be chosen
def test_only_records_that_fit_can_be_chosen(w):
    _save(w, **_asks_invoice(w, OPEN))
    assert [x["key"].upper() for x in _choices(w)["items"]] == ["I1", "I3"]
    assert [x["key"].upper() for x in _choices(w, q="I3")["items"]] == ["I3"]
    assert _choices(w, q="I2")["items"] == []
    assert "cannot be chosen" in _run(w, 409, invoice=w.ids["I2"])["detail"]
    _run(w, invoice=w.ids["I1"])


def test_the_choice_can_depend_on_an_input_above(w):
    _save(w, **_asks_invoice(w, OPEN, {"property": "amount", "op": "gte", "with_parameter": "least"}))
    assert [x["key"].upper() for x in _choices(w, least=150)["items"]] == ["I3"]
    assert _choices(w)["items"] == []  # next to a blank there is nothing to compare with
    assert "cannot be chosen" in _run(w, 409, least=150, invoice=w.ids["I1"])["detail"]


def test_more_is_said_when_there_are_more(w, monkeypatch):
    from dragdata.datagram import forms
    monkeypatch.setattr(forms, "FOUND", 1)
    _save(w, **_asks_invoice(w, OPEN))
    got = _choices(w)
    assert len(got["items"]) == 1 and got["more"]


def test_a_hidden_property_cannot_decide(w):
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "status", "visible_to": "owner"})
    assert "hidden from some members" in _save(w, 422, **_asks_invoice(w, OPEN))["detail"]


def test_hiding_it_later_closes_the_action(w):
    editor = w.member("ed@example.com", "editor")
    _save(w, **_asks_invoice(w, OPEN))
    assert w.get("action-types", editor)["items"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "status", "visible_to": "owner"})
    assert w.get("action-types", editor)["items"] == []
    _choices(w, 403, editor)
    assert "hidden from some members" in _run(w, 409, invoice=w.ids["I1"])["detail"]


def test_a_hidden_start_closes_the_form(w):
    editor = w.member("ed@example.com", "editor")
    _save(w)
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "city", "visible_to": "owner"})
    w.call("POST", "action-types/move/form", {"object_id": w.ids["C1"]}, 403, editor)


def test_headings_and_help_are_kept_and_help_reaches_agents(w):
    _save(w, parameters=[{"name": "city", "section": "Where", "help": "As on the contract."}, {"name": "reason"}])
    a = w.get("action-types")["items"][0]
    assert (a["parameters"][0]["section"], a["parameters"][0]["help"]) == ("Where", "As on the contract.")
    assert not {"section", "help"} & set(a["parameters"][1]), "an older version can still read an input without them"
    said = AX.parameter_schema(a)["properties"]
    assert said["city"]["description"] == "city: As on the contract" and said["reason"]["description"] == "reason"
    _save(w, 422, parameters=[{"name": "city", "help": "x" * 301}, {"name": "reason"}])


# ------------------------------------------------------------------ checks
def test_a_check_passes_when_one_of_several_holds(w):
    _save(w, parameters=[{"name": "city"}], edits=[{"op": "set_property", "property": "city", "parameter": "city"}],
          checks=[{"parameter": "city", "op": "eq", "value": "Goa", "either": [{"person": "role", "op": "eq", "value": "owner"}],
                   "message": "Editors can only choose Goa"}])
    editor = w.member("ed@example.com", "editor")
    _run(w, city="Delhi")
    assert _run(w, 409, client=editor, city="Pune")["detail"] == "Editors can only choose Goa"
    _run(w, client=editor, city="Goa")


def test_a_check_compares_two_inputs_or_an_input_with_the_record(w):
    _save(w, parameters=[{"name": "start_on", "type": "date"}, {"name": "end_on", "type": "date", "required": False}, {"name": "city"}],
          edits=[{"op": "set_property", "property": "city", "parameter": "city"}],
          checks=[{"parameter": "end_on", "op": "gt", "with_parameter": "start_on", "either": [{"parameter": "end_on", "op": "is_empty"}], "message": "It ends first"},
                  {"parameter": "city", "op": "ne", "with_property": "city", "message": "It is there already"}])
    assert _run(w, 409, start_on="2026-05-02", end_on="2026-05-01", city="Goa")["detail"] == "It ends first"
    assert _run(w, 409, start_on="2026-05-02", city=w.props("C1")["city"])["detail"] == "It is there already"
    _run(w, start_on="2026-05-02", end_on="2026-05-03", city="Goa")


def test_nothing_about_a_person_holds_for_an_agent():
    for op in ("eq", "ne"):
        c = C.Condition(person="role", op=op, value="editor")
        assert not c.holds({}, {}, {})
        assert c.holds({}, {}, {"email": "a@example.com", "role": "editor" if op == "eq" else "owner"})


@pytest.mark.parametrize("bad", [
    {"parameter": "city", "op": "eq", "value": "x", "with_property": "city"},
    {"parameter": "city", "op": "eq", "with_parameter": "city", "with_property": "city"},
    {"parameter": "city", "op": "is_set", "with_property": "city"},
    {"parameter": "city", "op": "eq", "with_parameter": "nothing"},
    {"parameter": "city", "op": "is_set", "either": [{"parameter": "nothing", "op": "is_set"}]},
    {"parameter": "city", "op": "is_set", "either": [{"property": "nowhere", "op": "is_set"}]},
])
def test_a_check_that_cannot_work_is_refused(w, bad):
    _save(w, 422, checks=[{**bad, "message": "It is wrong"}])


# ------------------------------------------------------------------ everything else that reads a definition
def test_a_rename_reaches_the_form(w):
    _save(w, **_asks_invoice(w, OPEN, {"property": "amount", "op": "ne", "with_property": "city"}))
    w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "status", "to": "state"})
    w.call("POST", f"ontology/types/{w.type_id}/rename-property", {"property": "city", "to": "town"})
    only = w.get("action-types")["items"][0]["parameters"][1]["only"]
    assert only[0]["property"] == "state" and only[1]["with_property"] == "town"
    assert [x["key"].upper() for x in _choices(w)["items"]] == ["I1", "I3"]


def test_what_a_property_is_used_for_names_the_form(w):
    _save(w, **{**_asks_invoice(w, OPEN), "checks": [{"parameter": "least", "op": "is_empty", "either": [{"property": "city", "op": "is_set"}], "message": "No city"}]})
    of = {r["how"] for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"] for r in u["reads"] if r["property"] == "status"}
    assert "limits what can be chosen" in of
    assert {"a check"} <= {r["how"] for u in w.get(f"ontology/types/{w.type_id}/usage")["used_by"] for r in u["reads"] if r["property"] == "city"}


def test_an_older_version_can_still_read_an_action_that_uses_none_of_it(w):
    _save(w, parameters=[{"name": "city"}], checks=[{"parameter": "city", "op": "eq", "value": "Goa", "message": "Only Goa"}],
          edits=[{"op": "set_property", "property": "city", "parameter": "city"}])
    with w.dg.rt.engine.connect() as conn:
        d = conn.execute(sa.select(T.action_types.c.definition)).scalar_one()
    assert set(d["parameters"][0]) == {"name", "label", "type", "required", "choices", "object_type_id"}
    assert set(d["checks"][0]) == {"property", "parameter", "op", "value", "message"}


def test_agents_are_told_and_held_to_it(w):
    _save(w, parameters=[{"name": "why", "type": "choice", "choices": ["asked", "other"]},
                         {"name": "reason", "label": "Reason", "asked_if": [{"parameter": "why", "op": "eq", "value": "other"}]},
                         {"name": "invoice", "type": "object", "object_type_id": w.inv, "required": False, "only": [OPEN]}],
          edits=[{"op": "set_property", "property": "moveReason", "parameter": "reason"}, {"op": "add_link", "name": "about", "parameter": "invoice"}])
    got, err = _mcp(w)("datagram_actions")
    assert not err
    schema = got["actions"][0]["input_schema"]
    assert schema["required"] == ["why"]
    assert "only if why is other" in schema["properties"]["reason"]["description"]
    assert "status is open" in schema["properties"]["invoice"]["description"]


def test_a_rule_or_many_objects_cannot_use_a_form_that_differs(w):
    _save(w, parameters=[{"name": "city", "asked_if": [{"property": "city", "op": "is_set"}]}],
          edits=[{"op": "set_property", "property": "city", "parameter": "city"}])
    r = w.call("POST", "explore/actions/move/plan", {"explored": {"steps": [{"object_type_id": w.type_id, "conditions": []}]}, "parameters": {"city": "Goa"}}, 422)
    assert "one object at a time" in r["detail"]


def test_many_objects_with_a_form_that_is_the_same_for_all(w):
    _save(w)
    assert _form(w, None, why="other")["asked"] == ["city", "why", "reason"]
    p = w.call("POST", "explore/actions/move/plan", {"explored": {"steps": [{"object_type_id": w.type_id, "conditions": []}]}, "parameters": {"city": "Goa", "why": "asked"}})
    assert p["will"]


def test_an_action_that_starts_from_nothing_has_a_form(w):
    body = {"object_type_id": w.inv, "starts_from": "nothing",
            "parameters": [{"name": "number"}, {"name": "paid", "type": "boolean", "start": {"value": False}},
                           {"name": "paid_on", "type": "date", "start": {"special": "today"}, "asked_if": [{"parameter": "paid", "op": "eq", "value": True}]}],
            "edits": [{"op": "create_object", "object_type_id": w.inv, "key": "number", "values": [{"property": "paidOn", "parameter": "paid_on"}]}]}
    _save(w, **body)
    assert _form(w, None)["start"] == {"paid": False, "paid_on": T.now().date().isoformat()}
    assert _form(w, None, paid=True)["asked"] == ["number", "paid", "paid_on"]
    body["parameters"][0] = {"name": "number", "start": {"property": "status"}}
    assert "nothing" in str(_save(w, 422, **body)["detail"])


def _bill(w):
    """The interface Bill over invoices, with ``state`` for their status. Customers are not covered."""
    return w.call("PUT", "ontology/interfaces", {"name": "Bill", "properties": [{"name": "state"}, {"name": "size", "type": "decimal"}],
                                                 "implementations": [{"object_type_id": w.inv, "properties": {"state": "status", "size": "amount"}}]})["id"]


OPEN_BILL = {**OPEN, "property": "state"}


def _asks_bill(w, bill, **over):
    a = _asks_invoice(w, OPEN_BILL, **over)
    a["parameters"][1]["object_type_id"] = bill
    return a


def test_what_is_hidden_on_an_interface_closes_only_what_uses_it(w):
    editor = w.member("ed@example.com", "editor")
    _save(w, **_asks_bill(w, _bill(w)))
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "amount", "visible_to": "owner"})  # not what decides
    assert [x["key"].upper() for x in _choices(w, client=editor)["items"]] == ["I1", "I3"]
    assert w.get("action-types", editor)["items"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "status", "visible_to": "owner"})
    _choices(w, 403, editor)
    assert w.get("action-types", editor)["items"] == []


@pytest.mark.parametrize("approval", [False, True])
def test_a_run_that_chose_by_a_property_hidden_later_is_hidden_too(w, approval):
    """That the record could be chosen says what the property held then."""
    editor = w.member("ed@example.com", "editor")
    _save(w, **_asks_bill(w, _bill(w), requires_approval=approval))
    _run(w, invoice=w.ids["I1"])
    seen = lambda: [r for r in w.get("action-runs", editor)["items"] if r["action_name"] == "move"]  # noqa: E731
    asked = lambda: [r for r in w.get("reviews", editor)["items"] if r["kind"] == "action_run"]  # noqa: E731
    assert len(seen()) == 1 and len(asked()) == approval
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "status", "visible_to": "owner"})
    assert seen() == [] and asked() == []


def test_an_interface_keeps_what_a_choice_on_itself_uses(w):
    bill = _bill(w)
    _save(w, **{**_asks_bill(w, bill), "object_type_id": bill, "edits": [{"op": "set_property", "property": "size", "parameter": "least"}],
                "lookups": [{"name": "its_size", "chosen": "invoice", "property": "size"}],
                "checks": [{"lookup": "its_size", "op": "gt", "value": 0, "message": "Empty"}]})
    r = w.call("PUT", "ontology/interfaces", {"name": "Bill", "properties": [{"name": "size", "type": "decimal"}],
                                              "implementations": [{"object_type_id": w.inv, "properties": {"size": "amount"}}]}, 409)
    assert "uses state" in r["detail"]


def test_an_empty_list_to_compare_with_can_be_read_again(w):
    none = {"op": "in", "value": []}
    _save(w, **{**_asks_invoice(w, {"property": "status", **none}), "checks": [
        {"parameter": "least", "op": "is_empty", "message": "Not now", "either": [{"property": "city", **none}]}]})
    assert _choices(w)["items"] == []
    _save(w, parameters=[{"name": "city"}, {"name": "reason", "asked_if": [{"parameter": "city", **none}]}])
    assert _form(w, city="Goa")["asked"] == ["city"]


def test_a_date_written_another_way_asks_the_same(w):
    _save(w, parameters=[{"name": "on", "type": "date"}, {"name": "note", "asked_if": [{"parameter": "on", "op": "eq", "value": "2026-12-31"}]}],
          edits=[{"op": "set_property", "property": "movedOn", "parameter": "on"}, {"op": "set_property", "property": "moveNote", "parameter": "note"}])
    assert _form(w, on="20261231")["asked"] == _form(w, on="2026-12-31")["asked"] == ["on", "note"]
    assert _form(w, on="2026")["asked"] == ["on"]


def test_a_long_number_to_start_with_keeps_its_digits(w):
    _save(w, parameters=[{"name": "amount", "type": "number", "start": {"value": "9007199254740993"}}],
          edits=[{"op": "set_property", "property": "amount", "parameter": "amount"}])
    assert _form(w)["start"]["amount"] == "9007199254740993"  # as text: a browser would round the number


def test_the_form_for_a_rule_leaves_out_what_depends_on_who_asks(w):
    _save(w, parameters=[{"name": "city"}, {"name": "note", "asked_if": [{"person": "role", "op": "eq", "value": "owner"}]}],
          edits=[{"op": "set_property", "property": "city", "parameter": "city"}, {"op": "set_property", "property": "moveNote", "parameter": "note"}])
    assert _form(w, None)["asked"] == ["city", "note"]
    r = w.call("POST", "action-types/move/form", {"parameters": {}, "for_rule": True})
    assert r["asked"] == ["city"]
