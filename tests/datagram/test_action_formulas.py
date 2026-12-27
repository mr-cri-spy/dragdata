"""A formula inside an action: worked out from the record, the inputs and what was looked up above it."""
from __future__ import annotations

import pytest

from .test_actions import Client, _mcp

INVOICES = b"invoice_id,customer_id,amount,due,note\nI1,C1,100,2026-05-01,first\nI2,C2,250.5,2026-06-01,second\nI3,C1,,2026-07-01,third\n"


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", INVOICES)])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    c.inv = next(t["id"] for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    return c


OFF = {"name": "after", "label": "After discount", "formula": "round(amount * (1 - discount / 100), 2)",
       "inputs": [{"name": "amount", "property": "amount"}, {"name": "discount", "parameter": "discount"}]}


def _save(w, status=200, client=None, **over):
    return w.call("PUT", "action-types", {
        "name": "reduce", "title": "Give a discount", "object_type_id": w.inv, "requires_approval": False,
        "parameters": [{"name": "discount", "type": "number"}], "lookups": [OFF],
        "checks": [{"lookup": "after", "op": "gte", "value": 50, "message": "That is too much"}],
        "edits": [{"op": "set_property", "property": "net", "lookup": "after"}], **over}, status, client)


def _run(w, key="I1", status=200, **parameters):
    return w.call("POST", "action-types/reduce/runs", {"object_id": w.ids[key], "parameters": parameters}, status)


def _look(w, key="I1", status=200, client=None, **parameters):
    return w.call("POST", "action-types/reduce/worked-out", {"object_id": w.ids[key], "parameters": parameters}, status, client)


def test_it_is_shown_checked_and_written(w):
    _save(w)
    assert _look(w, discount=12.5) == {"items": [{"name": "after", "label": "After discount", "value": 87.5, "written": True}], "refused": None}
    assert _look(w, discount=60)["refused"] == "That is too much"
    assert _run(w, status=409, discount=60)["detail"] == "That is too much"
    _run(w, discount=12.5)
    assert w.props("I1")["net"] == 87.5
    assert next(p for t in w.get("ontology")["object_types"] if t["id"] == w.inv for p in t["properties"] if p["name"] == "net")["type"] == "decimal"


def test_unknown_is_not_zero(w):
    _save(w)
    assert _look(w, "I3", discount=10)["items"][0]["value"] is None
    assert _run(w, "I3", 409, discount=10)["detail"] == "That is too much"  # a blank passes no such check


def test_the_one_who_approves_agrees_to_the_value(w):
    _save(w, requires_approval=True)
    run = _run(w, discount=10)
    w.call("POST", f"objects/{w.ids['I1']}/properties", {"property": "amount", "value": 200, "note": ""})
    r = w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, 409)
    assert "not the same" in r["detail"] and "net" not in w.props("I1")


def test_a_price_of_a_chosen_record_times_a_quantity(w):
    """One lookup uses what another above it found."""
    _save(w, object_type_id=w.type_id, checks=[], parameters=[{"name": "invoice", "type": "object", "object_type_id": w.inv}, {"name": "times", "type": "number"}],
          lookups=[{"name": "price", "chosen": "invoice", "property": "amount"},
                   {"name": "whole", "formula": "price * times", "inputs": [{"name": "price", "lookup": "price"}, {"name": "times", "parameter": "times"}]}],
          edits=[{"op": "set_property", "property": "worth", "lookup": "whole"}])
    w.call("POST", "action-types/reduce/runs", {"object_id": w.ids["C1"], "parameters": {"invoice": w.ids["I2"], "times": 3}})
    assert w.props("C1")["worth"] == 751.5


def test_dates_and_texts(w):
    _save(w, checks=[], parameters=[{"name": "days", "type": "number"}],
          lookups=[{"name": "new_due", "type": "date", "formula": "max(due, now) + days",
                    "inputs": [{"name": "due", "property": "due"}, {"name": "now", "special": "today"}, {"name": "days", "parameter": "days"}]},
                   {"name": "said", "type": "text", "formula": 'concat(upper(note), " until ", until)',
                    "inputs": [{"name": "note", "property": "note"}, {"name": "until", "lookup": "new_due"}]}],
          edits=[{"op": "set_property", "property": "due", "lookup": "new_due"}, {"op": "set_property", "property": "said", "lookup": "said"}])
    _run(w, days=30)
    got = w.props("I1")
    assert got["due"] >= "2026-05-31" and got["said"] == f"FIRST until {got['due']}"


def test_an_action_that_starts_from_nothing_can_calculate(w):
    body = {"starts_from": "nothing", "checks": [], "parameters": [{"name": "number"}, {"name": "pieces", "type": "number"}],
            "lookups": [{"name": "whole", "formula": "pieces * 12", "inputs": [{"name": "pieces", "parameter": "pieces"}]}],
            "edits": [{"op": "create_object", "object_type_id": w.inv, "key": "number", "values": [{"property": "amount", "lookup": "whole"}]}]}
    _save(w, **body)
    w.call("POST", "action-types/reduce/runs", {"parameters": {"number": "I9", "pieces": 4}})
    i9 = next(o["id"] for o in w.get("objects?size=50")["items"] if o["key"].upper() == "I9")
    assert w.get(f"objects/{i9}")["object"]["properties"]["amount"] == 48
    body["lookups"][0]["inputs"][0] = {"name": "pieces", "property": "amount"}
    assert "nothing" in str(_save(w, 422, **body)["detail"])


@pytest.mark.parametrize("over, says", [
    ({"formula": "amount * rate"}, "no property 'rate'"),
    ({"formula": "amount *"}, "stops too early"),
    ({"formula": "amount > 5"}, "gives a yes or no"),
    ({"formula": "count(Invoice)"}, "linked records"),
    ({"type": "date"}, "gives a number"),
    ({"inputs": [{"name": "amount", "property": "nowhere"}, OFF["inputs"][1]]}, "not a property"),
    ({"inputs": [{"name": "amount", "lookup": "after"}, OFF["inputs"][1]]}, "above it"),
    ({"inputs": [{"name": "amount", "parameter": "other"}, OFF["inputs"][1]]}, "unknown parameter"),
    ({"formula": "amount * 2"}, "does not use 'discount'"),
    ({"query": "sq_1"}, "a lookup takes"),
])
def test_a_formula_that_cannot_work_is_refused_when_it_is_saved(w, over, says):
    assert says in str(_save(w, 422, lookups=[{**OFF, **over}])["detail"])


def test_a_record_is_not_a_value(w):
    r = _save(w, 422, parameters=[{"name": "discount", "type": "object", "object_type_id": w.inv}])
    assert "is a record" in r["detail"]


def test_what_is_hidden_is_not_worked_with(w):
    editor = w.member("ed@example.com", "editor")
    _save(w)
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "amount", "visible_to": "owner"})
    assert "hidden" in _run(w, status=409, discount=10)["detail"]
    _look(w, status=403, client=editor, discount=10)
    assert "hidden" in _save(w, 422)["detail"]


def test_a_rename_and_what_uses_it(w):
    _save(w)
    uses = [r for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"] for r in u["reads"] if r["property"] == "amount"]
    assert "works something out with it" in {r["how"] for r in uses}
    w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "amount", "to": "gross"})
    _run(w, discount=10)
    assert w.props("I1")["net"] == 90


def test_it_works_through_an_interface_with_the_names_of_each_type(w):
    f = w.call("PUT", "ontology/interfaces", {"name": "Bill", "properties": [{"name": "value", "type": "decimal"}],
                                              "implementations": [{"object_type_id": w.inv, "properties": {"value": "amount"}}]})
    _save(w, object_type_id=f["id"], checks=[], lookups=[{**OFF, "formula": "value * 2 - discount", "inputs": [{"name": "value", "property": "value"}, OFF["inputs"][1]]}],
          edits=[{"op": "set_property", "property": "value", "lookup": "after"}])
    _run(w, discount=1)
    assert w.props("I1")["amount"] == 199


def test_an_agent_sees_that_something_is_worked_out(w):
    _save(w)
    got, err = _mcp(w)("datagram_actions")
    assert not err and got["actions"][0]["looks_up"] == ["After discount"]


def test_a_long_whole_number_is_sent_back_as_it_was_shown(w):
    _save(w, parameters=[{"name": "count", "type": "number"}], checks=[],
          lookups=[{"name": "after", "formula": "count + 1", "inputs": [{"name": "count", "parameter": "count"}]}])
    [shown] = _look(w, count="9007199254740992")["items"]
    assert shown["value"] == "9007199254740993"  # as text: a browser would round the number
    run = {"object_id": w.ids["I1"], "parameters": {"count": "9007199254740992"}}
    assert "not the same any more" in w.call("POST", "action-types/reduce/runs", {**run, "worked_out": {"after": "9007199254740992"}}, 409)["detail"]
    w.call("POST", "action-types/reduce/runs", {**run, "worked_out": {"after": shown["value"]}})
    assert w.props("I1")["net"] == 9007199254740993


def test_as_many_values_as_an_action_can_work_out(w):
    names = ["aa", "bb", "cc", "dd", "ee"]
    _save(w, checks=[], lookups=[{"name": n, "formula": "discount + 1", "inputs": [{"name": "discount", "parameter": "discount"}]} for n in names],
          edits=[{"op": "set_property", "property": f"net_{n}", "lookup": n} for n in names])
    w.call("POST", "action-types/reduce/runs", {"object_id": w.ids["I1"], "parameters": {"discount": 1}, "worked_out": dict.fromkeys(names, 2)})
    assert w.props("I1")["net_ee"] == 2
