"""An action whose function gives every linked record a value of its own, such as a payment spread over the oldest invoices."""
from __future__ import annotations

import pytest

from dragdata.datagram import interfaces as I

from .test_actions import Client, _mcp
from .test_interface_links import _action, _run as _run_on_party, w as party  # noqa: F401

# The records come sorted by their date, so the oldest is first. A blank leaves an invoice as it is.
SPREAD = '''def spread(received: number, open: list[number]) -> list[number | None]:
    """What each invoice gets of a payment, the first one first."""
    out = []
    for amount in open:
        part = min(received, amount)
        received -= part
        out.append(part if part > 0 else None)
    return out
'''
GIVES = [{"given": [120, [100, 50, 30]], "gives": [100, 20, None]}]


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", b"invoice_id,customer_id,amount,due,paid\nI1,C1,100,2026-05-01,0\nI2,C1,200,2026-03-01,0\n"
                                      b"I3,C1,300,2026-04-01,0\nI4,C2,400,2026-01-01,0\n")])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    onto = c.get("ontology")
    c.inv = next(t["id"] for t in onto["object_types"] if t["name"] == "Invoice")
    c.link = next(lt["id"] for lt in onto["link_types"] if {lt["source_type_id"], lt["target_type_id"]} == {c.inv, c.type_id})
    _code(c, SPREAD, GIVES)
    return c


def _code(w, code, examples, status=200, replaces=0):
    return w.call("PUT", "functions", {"code": code, "examples": examples, "replaces": replaces}, status)


def _edit(w, inputs=None, **each):
    return {"op": "set_linked", "link_type_id": w.link, "property": "paid", "each": {"function": "spread", "sort_by": "due", "inputs": inputs or [
        {"name": "received", "parameter": "received"}, {"name": "open", "linked": "amount"}], **each}}


def _save(w, status=200, edit=None, **over):
    return w.call("PUT", "action-types", {
        "name": "receive", "title": "Record a payment", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "received", "type": "number"}], "edits": [edit or _edit(w)], **over}, status)


def _look(w, received=250, key="C1"):
    return w.call("POST", "action-types/receive/worked-out", {"object_id": w.ids[key], "parameters": {"received": received}})


def _run(w, received=250, status=200, key="C1", **over):
    return w.call("POST", "action-types/receive/runs", {"object_id": w.ids[key], "parameters": {"received": received}, **over}, status)


def _task(w):
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run" and t["status"] == "open"]
    return task


def _paid(w):
    return [w.props(k)["paid"] for k in ("I1", "I2", "I3", "I4")]


# --------------------------------------------------------------------------- lists as an answer
def test_a_function_gives_a_list(w):
    [f] = w.get("functions")["items"]
    assert f["gives"] == "list of number"
    no_blank = SPREAD.replace("number | None]:", "number]:").replace("spread", "sure")
    assert "Say so with | None" in _code(w, no_blank, GIVES, 422)["detail"]
    mixed = "def mixed(x: number) -> list[number]:\n    return [x, str(x)]\n"
    assert "a list with a text in it" in _code(w, mixed, [{"given": [1], "gives": [1, 1]}], 422)["detail"]
    assert "not what the example says" in _code(w, SPREAD, [{"given": [120, [100]], "gives": [100, 20]}], 422, 1)["detail"]


def test_a_formula_still_gives_one_value(w):
    first = "def first_of(given: list[number | None]) -> number | None:\n    return given[0]\n"
    first = first.replace(" -> number | None", " -> number")
    _code(w, first, [{"given": [[3, 4]], "gives": 3}])
    put = lambda formula, status=200: w.call("PUT", f"ontology/types/{w.type_id}/formulas", {"name": "got", "formula": formula}, status)  # noqa: E731
    assert "a formula gives one value" in put("spread(10, list(Invoice, amount))", 422)["detail"]
    put("first_of(spread(10, list(Invoice, amount)))")
    assert next(c["value"] for c in w.obj("C1")["calculated"] if c["name"] == "got") == 10


# --------------------------------------------------------------------------- the action
def test_the_oldest_invoice_gets_it_first_and_one_undo_takes_it_back(w):
    _save(w)
    shown = _look(w)["shares"]
    assert shown == {"linked:0": {w.ids["I2"]: 200, w.ids["I3"]: 50}}
    run = _run(w, worked_out=shown)
    assert _paid(w) == [0, 200, 50, 0]
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert _paid(w) == [0, 0, 0, 0]


def test_what_was_not_shown_is_not_done(w):
    _save(w)
    shown = _look(w)["shares"]
    w.call("POST", f"objects/{w.ids['I2']}/properties", {"property": "amount", "value": "150"})
    assert "not the same any more" in _run(w, status=409, worked_out=shown)["detail"]
    assert "not the same any more" in _run(w, status=409, worked_out={})["detail"]
    assert _paid(w) == [0, 0, 0, 0]


def test_the_approver_agrees_to_each_value(w):
    _save(w, requires_approval=True)
    _run(w)
    task = _task(w)
    assert task["payload"]["worked_out"] == {"linked:0": {w.ids["I2"]: 200, w.ids["I3"]: 50}}
    w.call("POST", f"objects/{w.ids['I2']}/properties", {"property": "amount", "value": "240"})
    assert "not the same any more" in w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]
    w.call("POST", f"objects/{w.ids['I2']}/properties", {"property": "amount", "value": "200"})
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert _paid(w) == [0, 200, 50, 0]


def test_a_changed_function_counts_as_a_changed_value(w):
    _save(w, requires_approval=True)
    _run(w)
    task = _task(w)
    _code(w, SPREAD.replace("min(received, amount)", "min(received, amount, 70)"), [{"given": [120, [100, 50, 30]], "gives": [70, 50, None]}], replaces=1)
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)


def test_nothing_unknown_is_written(w):
    _save(w)
    w.call("POST", f"objects/{w.ids['I3']}/properties", {"property": "amount", "value": ""})
    assert "needs open" in _look_problem(w)
    assert "no value for it on one of the linked records" in _run(w, status=409)["detail"]
    assert "Nothing to change" in _run(w, 0, 409, key="C2")["detail"]
    _run(w, 10, key="C2")
    assert _paid(w) == [0, 0, 0, 10]


def _look_problem(w):
    return _look(w)["refused"]


def test_a_wrong_number_of_values(w):
    _code(w, SPREAD.replace("return out", "return out[:1]"), [{"given": [120, [100, 50, 30]], "gives": [100]}], replaces=1)
    _save(w)
    assert "a value for each of the 3 linked records, and it gave 1" in _run(w, status=409)["detail"]


def test_only_some_records_and_values_of_the_object(w):
    edit = {**_edit(w, [{"name": "received", "property": "creditLimit"}, {"name": "open", "linked": "amount"}]),
            "only_if": {"property": "due", "op": "gte", "value": "2026-04-01"}}
    _save(w, edit=edit, parameters=[])
    w.call("POST", "action-types/receive/runs", {"object_id": w.ids["C1"], "parameters": {}})
    assert _paid(w) == [100, 0, 300, 0]


# --------------------------------------------------------------------------- the definition
@pytest.mark.parametrize(("change", "why"), [
    ({"function": "nobody"}, "There is no function"),
    ({"sort_by": "nothing"}, "not a property of Invoice"),
    ({"inputs": [{"name": "received", "parameter": "received"}]}, "Say what fills in open"),
    ({"inputs": [{"name": "received", "parameter": "received"}, {"name": "open", "linked": "amount"}, {"name": "x", "value": 1}]}, "no input x"),
    ({"inputs": [{"name": "received", "parameter": "received"}, {"name": "open", "linked": "due"}]}, "would get a list of date"),
    ({"inputs": [{"name": "received", "linked": "amount"}, {"name": "open", "linked": "amount"}]}, "would get a list of number"),
])
def test_what_could_never_work_is_refused(w, change, why):
    assert why in _save(w, 422, _edit(w, **change))["detail"]


def test_what_it_gives_has_to_fit_the_property(w):
    assert "due is a date" in _save(w, 422, {**_edit(w), "property": "due"})["detail"]
    _code(w, "def one(open: list[number]) -> number:\n    return 1\n", [{"given": [[1]], "gives": 1}])
    assert "it has to give a list" in _save(w, 422, _edit(w, [{"name": "open", "linked": "amount"}], function="one"))["detail"]
    _save(w, 422, {**_edit(w), "value": 3})


def test_the_function_stays_while_an_action_uses_it(w):
    _save(w)
    assert w.get("functions")["items"][0]["used_by"] == ["Record a payment"]
    assert "Record a payment uses" in w.call("DELETE", "functions/spread?version=1", None, 409)["detail"]


def test_a_rename_reaches_it(w):
    _save(w)
    w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "amount", "to": "gross"})
    w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "due", "to": "dueOn"})
    each = w.get("action-types")["items"][0]["edits"][0]["each"]
    assert each["sort_by"] == "dueOn" and each["inputs"][1] == {"name": "open", "linked": "gross"}
    _run(w)
    assert _paid(w) == [0, 200, 50, 0]


@pytest.mark.parametrize("prop", ["amount", "due"])
def test_what_is_hidden_from_someone_is_not_worked_with(w, prop):
    _save(w)
    run = _run(w)
    viewer = w.member("vi@example.com", "viewer")
    assert run["id"] in [r["id"] for r in w.get("action-runs", viewer)["items"]]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": prop, "visible_to": "owner"})
    assert "hidden from some members" in _run(w, 300, 409)["detail"]
    assert "hidden from some members" in _save(w, 409)["detail"]
    assert w.get("action-types", viewer)["items"] == [] and w.get("action-runs", viewer)["items"] == []


def test_an_agent_asks_for_it(w):
    _save(w)
    out, failed = _mcp(w)("datagram_submit_action", action="receive", object_id=w.ids["C1"], parameters={"received": 250}, rationale="It came in today")
    assert not failed, out
    task = _task(w)
    assert task["payload"]["worked_out"]["linked:0"] == {w.ids["I2"]: 200, w.ids["I3"]: 50}


def test_on_an_interface_each_type_uses_its_own_link(party):  # noqa: F811
    note = 'def notes(old: list[text], city: text | None) -> list[text]:\n    return [f"{s} in {city}" for s in old]\n'
    _code(party, note, [{"given": [["open"], "Pune"], "gives": ["open in Pune"]}])
    edit = {"op": "set_linked", "link_type_id": "documents", "property": "status", "each": {
        "function": "notes", "inputs": [{"name": "old", "linked": "status"}, {"name": "city", "property": "city"}]}}
    _action(party, edits=[edit])
    with party.dg.rt.engine.connect() as conn:
        assert "city" in dict(I._users(conn, party.ws, party.party))["Stop documents"]
    was = party.props("B1")["status"]
    _run_on_party(party, "S1")
    assert party.props("B1")["status"].startswith(f"{was} in ")
