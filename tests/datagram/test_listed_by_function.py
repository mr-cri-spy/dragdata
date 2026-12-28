"""Metrics and rules about the objects that a function in code lists: the right ones, only today, and nothing hidden told."""
from __future__ import annotations

import pytest

from dragdata.datagram import automations as AU

from . import test_by_function as base
from .test_by_function import OWES, _code, _edit

w = base.w  # the workspace with customers, invoices and bookings

# The fewest customers who together owe most of what is owed: no condition on one customer says that.
FEW = '''def few(share: number, state: text | None) -> list[Customer]:
    """The fewest customers who owe most of it."""
    owed = []
    for c in find(Customer):
        owed.append([sum([i.amount - i.paid for i in c.linked(Invoice)]), c])
    total = sum([o[0] for o in owed])
    out, so_far = [], 0
    for o in sorted(owed, key=lambda o: o[0], reverse=True):
        if so_far < total * share:
            out.append(o[1])
            so_far += o[0]
    return out
'''


def _rule(w, status=200, client=None, op="in", function="few", inputs=None, name="big_few", kind="rule", about="Customer", **over):
    return w.call("PUT", "measures", {"kind": kind, "name": name, "title": "Who owes most", "object_type_id": w.types[about]["id"],
                                      "conditions": [{"function": function, "op": op, "inputs": {"share": 0.5} if inputs is None else inputs}], **over}, status, client)


def _now(w, name="big_few", client=None):
    return w.call("GET", f"measures/{name}", None, 200, client)


def _ids(m):
    return sorted(o["key"].upper() for o in m["result"]["objects"])


def test_a_rule_finds_what_the_function_lists(w):
    _code(w, FEW)
    _rule(w)
    m = _now(w)
    assert _ids(m) == ["C1"] and m["conditions"][0]["function"] == "few" and "query" not in m["conditions"][0]
    _rule(w, op="not_in")
    assert _ids(_now(w)) == ["C2", "C3"]
    _rule(w, inputs={"share": 0.9})
    assert _ids(_now(w)) == ["C1", "C2"]
    _rule(w)
    _edit(w, "I3", "paid", 300)  # it follows the data
    assert _ids(_now(w)) == ["C2"]


def test_a_metric_adds_up_what_the_function_lists(w):
    _code(w, "def unpaid(least: number) -> list[Invoice]:\n    return [i for i in find(Invoice) if i.amount - i.paid >= least]\n")
    _rule(w, name="big_open", kind="metric", about="Invoice", function="unpaid", inputs={"least": 200}, aggregate="sum", property="amount")
    m = _now(w, "big_open")
    assert m["result"]["value"] == 900 and m["result"]["objects_used"] == 3
    w.call("PUT", "measures", {"kind": "metric", "name": "rest", "title": "The rest", "object_type_id": w.types["Invoice"]["id"], "aggregate": "sum", "property": "amount", "minus": ["big_open"]})
    assert _now(w, "rest")["result"]["value"] == 100
    h = w.get("measures/rest/history?days=30")
    assert [p["value"] for p in h["points"]] == [100] and "only for today" in h["note"]


@pytest.mark.parametrize("code, over, status, why", [
    (OWES, {"function": "owes"}, 422, "list of records"),
    (FEW, {"inputs": {}}, 422, "share of few needs a value"),
    (FEW, {"inputs": {"share": 1, "odd": 1}}, 422, "no input odd"),
    (FEW, {"inputs": {"share": "much"}}, 422, "number"),
    (FEW, {"about": "Invoice"}, 422, "lists Customer, and not Invoice"),
    (FEW, {"function": "gone"}, 404, "no function 'gone'"),
    ("def theirs(c: Customer) -> list[Invoice]:\n    return c.linked(Invoice)\n", {"function": "theirs", "about": "Invoice", "inputs": {}}, 422, "none to give"),
    ("def bad(x: number) -> list[Customer]:\n    return [c for c in find(Customer) if 1 / x > 1]\n", {"function": "bad", "inputs": {"x": 0}}, 409, "could not work it out"),
])
def test_what_could_never_list_objects_is_refused(w, code, over, status, why):
    _code(w, code)
    assert why in str(_rule(w, status, **over)["detail"])


@pytest.mark.parametrize("condition", [
    {"function": "few", "op": "eq", "value": 1}, {"function": "few", "op": "in", "value": ["a"]}, {"function": "few", "query": "sq_x", "op": "in"}])
def test_a_condition_is_one_thing(w, condition):
    w.call("PUT", "measures", {"kind": "rule", "name": "odd_one", "title": "Odd one", "object_type_id": w.types["Customer"]["id"], "conditions": [condition]}, 422)


def test_the_function_stays_as_long_as_it_is_used(w):
    _code(w, FEW)
    _rule(w)
    [f] = w.get("functions")["items"]
    assert f["used_by"] == ["Who owes most"]
    assert "Who owes most uses few" in w.call("DELETE", "functions/few?version=1", None, 409)["detail"]
    assert "same kind" in _code(w, FEW.replace("share: number", "share: text"), 409, replaces=1)["detail"]
    _code(w, FEW.replace("reverse=True", "reverse=False"), replaces=1)  # what it does can change
    assert _ids(_now(w)) == ["C1", "C2", "C3"]


def test_nothing_hidden_is_told(w):
    v = w.member("v@example.com", "viewer")
    _code(w, FEW)
    _rule(w)
    assert _ids(_now(w, client=v)) == ["C1"]
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "editor"})
    for who in (v, None):  # the same for everyone
        m = _now(w, client=who)
        assert m["result"] is None and "hidden from some members" in m["problem"] and "paid" not in m["problem"]


def test_not_for_a_limited_member_or_an_explore_page(w):
    _code(w, FEW)
    _rule(w)
    assert next(m for m in w.get("measures")["items"] if m["name"] == "big_few")["counts_links"] is True
    w.call("POST", "explore", {"steps": [{"object_type_id": w.types["Customer"]["id"], "conditions": [{"function": "few", "inputs": {"share": 1}, "op": "in"}]}]}, 422)


def test_what_uses_a_property_and_a_new_name(w):
    _code(w, FEW)
    _rule(w)
    used = {(u["kind"], u["title"]): u["reads"] for u in w.get(f"ontology/types/{w.types['Invoice']['id']}/usage")["used_by"]}
    assert {r["property"] for r in used["rule", "Who owes most"]} == {"amount", "paid"}
    w.call("POST", f"ontology/types/{w.types['Invoice']['id']}/rename-property", {"property": "paid", "to": "settled"})
    assert _ids(_now(w)) == ["C1"]


def test_a_rule_asks_for_an_action(w):
    _code(w, FEW)
    _rule(w)
    w.call("PUT", "action-types", {"name": "mark", "title": "Mark", "object_type_id": w.types["Customer"]["id"], "requires_approval": True, "parameters": [], "checks": [],
                                   "edits": [{"op": "set_property", "property": "flag", "value": "yes"}]})
    w.call("POST", "automations", {"rule": "big_few", "action": "mark", "parameters": {}})
    assert AU.check_one(w.dg.rt.engine)
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run"]
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert w.props("C1")["flag"] == "yes"


def test_a_suggested_change_says_it_in_words(w):
    e = w.member("e@example.com", "editor")
    _code(w, FEW)
    w.call("PATCH", "", {"settings": {"review_definitions": True}})
    _rule(w, client=e)
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "definition"]
    assert "is listed by the function few with share: 0.5" in str(task)


def test_a_request_hides_what_the_function_read_under_a_name_it_worked_out(w):
    """The code never says `.paid`, so only a run of it tells."""
    _code(w, "def open_ones(names: text) -> list[Invoice]:\n    p = names.split()\n    return [i for i in find(Invoice) if i[p[0]] > i[p[1]]]\n")
    _rule(w, about="Invoice", function="open_ones", inputs={"names": "amount paid"})
    w.call("PUT", "action-types", {"name": "mark", "title": "Mark", "object_type_id": w.types["Invoice"]["id"], "requires_approval": True, "parameters": [], "checks": [],
                                   "edits": [{"op": "set_property", "property": "flag", "value": "yes"}]})
    w.call("POST", "automations", {"rule": "big_few", "action": "mark", "parameters": {}})
    assert AU.check_one(w.dg.rt.engine)
    viewer = w.member("v@example.com", "viewer")
    assert "Who owes most" in str(w.get("reviews?status=all", viewer))
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    assert "Who owes most" not in str(w.get("reviews?status=all", viewer)) and "Who owes most" in str(w.get("reviews?status=all"))


def test_a_function_that_only_counts_the_records_is_told_as_a_use(w):
    _code(w, "def busy(least: number) -> list[Customer]:\n    if len(find(Booking)) >= least:\n        return find(Customer)\n    return []\n")
    _rule(w, function="busy", inputs={"least": 1})
    used = {(u["kind"], u["title"]): u["reads"] for u in w.get(f"ontology/types/{w.types['Booking']['id']}/usage")["used_by"]}
    assert [(r["property"], r["how"]) for r in used["rule", "Who owes most"]] == [(None, "a function in code reads these objects")]


def test_a_request_names_what_decided_its_match(w, monkeypatch):
    """Someone changes the invoice between finding it and noting what was read for that. ``paid`` is read of I4 alone."""
    _code(w, "def open_ones(names: text) -> list[Invoice]:\n    p = names.split()\n"
             "    return [i for i in find(Invoice) if i[p[0]] > i[p[1] if i.state == \"held\" else p[0]]]\n")
    _rule(w, about="Invoice", function="open_ones", inputs={"names": "amount paid"})
    w.call("PUT", "action-types", {"name": "mark", "title": "Mark", "object_type_id": w.types["Invoice"]["id"], "requires_approval": True, "parameters": [], "checks": [],
                                   "edits": [{"op": "set_property", "property": "flag", "value": "yes"}]})
    w.call("POST", "automations", {"rule": "big_few", "action": "mark", "parameters": {}})
    matching = AU._matching

    def and_then_an_edit(*args):
        out = matching(*args)
        _edit(w, "I4", "state", "open")
        return out
    monkeypatch.setattr(AU, "_matching", and_then_an_edit)
    assert AU.check_one(w.dg.rt.engine)
    [task] = [t for t in w.get("reviews")["items"] if t["kind"] == "action_run"]
    assert [w.types["Invoice"]["id"], "paid"] in task["payload"]["reads"]


def test_an_input_that_is_filled_in_by_name_keeps_its_name(w):
    _code(w, FEW)
    _code(w, FEW.replace("share", "part"), replaces=1)  # nobody asks for it yet
    _code(w, FEW, replaces=2)
    _rule(w)
    said = _code(w, FEW.replace("share", "part"), 409, replaces=3)["detail"]
    assert "Who owes most fills in the inputs of few by their names, and share would be gone" in said
    assert "state is left out there and would need a value" in _code(w, FEW.replace("text | None", "text"), 409, replaces=3)["detail"]
    _code(w, FEW.replace("state", "place"), replaces=3)  # one that nobody fills in
    assert _ids(_now(w)) == ["C1"]
