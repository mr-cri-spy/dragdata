"""Functions that an owner puts together from steps, without code."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from dragdata.datagram import small_python as P
from dragdata.datagram.by_steps import MAX_STEPS, Steps

from .test_ask_model import w as model  # noqa: F401  a workspace whose model is a stand-in
from .conftest import H
from .test_by_function import _paid, _run, _save, w  # noqa: F401


def of(name, part=None, **more):
    return {"of": name, **({"part": part} if part else {}), **more}


def fixed(v, **more):
    return {"fixed": v, **more}


def conditions(*items, match="all"):
    return {"match": match, "tests": [{"left": a, "op": op, **({"right": b} if b is not None else {})} for a, op, b in items]}


SETTLE = {
    "name": "settle", "about": 'Pays the "oldest" open invoices first.',
    "inputs": [{"name": "customer", "type": "Customer"}, {"name": "received", "kind": "number"}],
    "steps": [
        {"do": "records", "name": "due_first", "linked_to": "customer", "link": "Invoice", "by": "due"},
        {"do": "for_each", "name": "invoice", "of": "due_first", "steps": [
            {"do": "calculate", "name": "owed", "start": of("invoice", "amount"), "then": [{"op": "-", "value": of("invoice", "paid")}]},
            {"do": "choose", "name": "share", "cases": [{"when": conditions((of("received"), "less", of("owed"))), "value": of("received")}], "otherwise": of("owed")},
            {"do": "when", "when": conditions((of("share"), "more", fixed(0))), "steps": [
                {"do": "change", "of": "invoice", "set": [{"property": "paid", "value": of("share")}]},
                {"do": "create", "name": "booked", "type": "Booking", "set": [{"property": "amount", "value": of("share")}]},
                {"do": "link", "of": "booked", "to": "invoice"},
                {"do": "calculate", "name": "received", "start": of("received"), "then": [{"op": "-", "value": of("share")}]}]}]}],
    "gives": {}}
OWES = {
    "name": "owes", "inputs": [{"name": "customer", "type": "Customer"}],
    "steps": [
        {"do": "records", "name": "opened", "linked_to": "customer", "link": "Invoice", "only": conditions(({"part": "due"}, "less", fixed("2026-04-01", is_date=True)))},
        {"do": "total", "name": "sum_of_all", "how": "sum", "of": "opened", "part": "amount"},
        {"do": "text", "name": "said", "text": "{customer.city} owes {sum_of_all}, \"as\" it's {{written}}"[:41]}],
    "gives": {"kind": "text", "value": of("said")}}


def _put(w, steps, status=200, examples=(), replaces=0):  # noqa: F811
    return w.call("PUT", "functions", {"steps": steps, "examples": list(examples), "replaces": replaces}, status)


def _try(w, steps, status=200, client=None, **inputs):  # noqa: F811
    return w.call("POST", "functions/run", {"steps": steps, "inputs": inputs}, status, client)


def _in(w, draft, method, path, body=None):  # noqa: F811
    out = w.c.request(method, f"/api/dg/workspaces/{w.ws}/{path}", json=body or {}, headers={**H, "X-DataGram-Draft": draft})
    assert out.status_code == 200, out.text
    return out.json()


def _why(steps):
    with pytest.raises(ValidationError) as exc:
        Steps.model_validate(steps)
    return str(exc.value)


# --------------------------------------------------------------------------- the text
def test_steps_become_code_that_the_reader_knows():
    s = Steps.model_validate(SETTLE)
    f = P.parsed(s.code())
    assert (f.gives, f.on_records, f.about) == (P.CHANGES, True, 'Pays the "oldest" open invoices first.')
    assert s.step_at(3) == "1" and s.step_at(5) == "2.1" and s.step_at(8) == "2.3.1" and s.step_at(1) is None


@pytest.mark.parametrize("text", ["'); delete(customer) #", 'a"""b', "back\\slash\nnew line", "{", "}", "it's"])
def test_what_is_written_stays_a_value(text):
    s = Steps.model_validate({"name": "say", "about": text, "inputs": [{"name": "x", "kind": "text"}], "steps": [
        {"do": "text", "name": "out", "text": text}], "gives": {"kind": "text", "value": of("out")}})
    assert P.parsed(s.code()).call(["x"], None) == text
    s = Steps.model_validate({"name": "say", "inputs": [{"name": "x", "kind": "text"}], "gives": {"kind": "text", "value": fixed(text)}})
    assert P.parsed(s.code()).call(["x"], None) == text


@pytest.mark.parametrize("name", ["", "a b", "x)", "if", "row", "find", "number", "Größe", "_a", "a\n"], ids=range(10))
def test_a_name_is_only_a_name(name):
    assert "cannot be a name" in _why({**OWES, "inputs": [{"name": name, "kind": "number"}]})
    for step in ({"do": "total", "name": name, "how": "count", "of": "customer"}, {"do": "for_each", "name": name, "of": "customer", "steps": OWES["steps"]}):
        assert "cannot be a name" in _why({**OWES, "steps": [step]})


@pytest.mark.parametrize("step", [
    {"do": "delete", "of": "customer); delete(x"}, {"do": "total", "name": "n", "how": "count", "of": "x)"}, {"do": "text", "name": "t", "text": "{x)}"},
    {"do": "calculate", "name": "n", "start": of("x + 1")}, {"do": "records", "name": "n", "among": "x]"}, {"do": "link", "of": "customer", "to": "x"}], ids=range(6))
def test_a_step_uses_only_names_from_before_it(step):
    s = Steps.model_validate({**OWES, "steps": [step], "gives": {}})
    with pytest.raises(ValueError, match="Step 1: nothing before it is called"):
        s.code()


def test_a_name_from_inside_is_gone_after_it():
    s = Steps.model_validate({**SETTLE, "steps": [*SETTLE["steps"], {"do": "delete", "of": "invoice"}]})
    with pytest.raises(ValueError, match="Step 3: nothing before it is called invoice"):
        s.code()


def test_there_is_an_end_to_steps():
    one = {"do": "calculate", "name": "n", "start": fixed(1)}
    deep = one
    for i in range(4):
        deep = {"do": "when", "when": conditions((fixed(1), "is", fixed(1))), "steps": [deep]}
    with pytest.raises(ValueError, match="deep inside each other"):
        Steps.model_validate({**OWES, "steps": [deep]}).code()
    many = {"do": "when", "when": conditions((fixed(1), "is", fixed(1))), "steps": [one] * MAX_STEPS}
    with pytest.raises(ValueError, match="can have 40 steps"):
        Steps.model_validate({**OWES, "steps": [many]}).code()


@pytest.mark.parametrize("op, right, given, gives", [
    ("is", fixed(5), 5, "yes"), ("is_not", fixed(5), 5, "no"), ("less", fixed(5), None, "no"), ("more", fixed(5), None, "no"), ("at_least", fixed(5), 5, "yes"),
    ("at_most", fixed(4.5), 5, "no"), ("blank", None, None, "yes"), ("not_blank", None, None, "no"), ("less", fixed(-5), -6, "yes")], ids=range(9))
def test_a_blank_meets_no_condition_but_that_it_is_blank(op, right, given, gives):
    from decimal import Decimal
    s = Steps.model_validate({"name": "f", "inputs": [{"name": "x", "kind": "number", "blank": True}], "steps": [
        {"do": "choose", "name": "out", "cases": [{"when": conditions((of("x"), op, right)), "value": fixed("yes")}], "otherwise": fixed("no")}],
        "gives": {"kind": "text", "value": of("out")}})
    assert P.parsed(s.code()).call([None if given is None else Decimal(given)], None) == gives


# --------------------------------------------------------------------------- in a workspace
def test_an_action_runs_one_made_of_steps(w):  # noqa: F811
    _put(w, SETTLE)
    _save(w)
    _run(w, 250)
    assert [float(x) for x in _paid(w)] == [50, 200, 0, 0]
    f = w.get("functions")["items"][0]
    assert f["steps"]["steps"][1]["steps"][2]["steps"][1]["type"] == "Booking" and "for invoice in due_first:" in f["code"]


def test_the_steps_go_with_their_version(w):  # noqa: F811
    _put(w, OWES)
    code = w.get("functions")["items"][0]["code"]
    w.call("PUT", "functions", {"code": code.replace("owes", "owes ", 1).replace("owes (", "owes("), "replaces": 1})
    f = w.get("functions")["items"][0]
    assert f["steps"] is None and f["earlier"][0]["steps"]["name"] == "owes"
    _put(w, f["earlier"][0]["steps"], replaces=2)
    assert w.get("functions")["items"][0]["steps"] == f["earlier"][0]["steps"]


def test_steps_win_over_code_that_comes_with_them(w):  # noqa: F811
    w.call("PUT", "functions", {"steps": OWES, "code": "def owes(customer: Customer) -> number:\n    return 1\n"})
    assert w.get("functions")["items"][0]["gives"] == "text"
    assert w.call("PUT", "functions", {"examples": []}, 422)


def test_one_that_reads_no_record_needs_an_example(w):  # noqa: F811
    s = {"name": "double", "inputs": [{"name": "x", "kind": "number"}], "steps": [
        {"do": "calculate", "name": "out", "start": of("x"), "then": [{"op": "*", "value": fixed(2)}]}], "gives": {"kind": "number", "value": of("out")}}
    assert "example" in _put(w, s, 422)["detail"]
    _put(w, s, examples=[{"given": [2], "gives": 4}])
    call = {**s, "name": "four_times", "steps": [{"do": "call", "name": "twice", "function": "double", "values": [of("x")]},
                                               {"do": "call", "name": "out", "function": "double", "values": [of("twice")]}]}
    _put(w, call, examples=[{"given": [2], "gives": 8}])
    seen = _try(w, call, x=3)
    assert seen["value"] == 12 and [(s["step"], s["name"], s["values"]) for s in seen["seen"]] == [("1", "twice", ["6"]), ("2", "out", ["12"])]


def test_what_is_wrong_is_said_of_the_step(w):  # noqa: F811
    s = {**OWES, "steps": [OWES["steps"][0], {**OWES["steps"][1], "part": "amuont"}, OWES["steps"][2]]}
    for out in (_put(w, s, 422), w.call("POST", "functions/try", {"steps": s}, 422), _try(w, s, 422, customer=w.ids["C1"])):
        assert out["detail"] == "Step 2: No type of record has a property amuont"


# --------------------------------------------------------------------------- trying one
def test_trying_shows_every_step_and_saves_nothing(w):  # noqa: F811
    out = _try(w, SETTLE, customer=w.ids["C1"], received=250)
    seen = {s["step"]: s for s in out["seen"]}
    assert seen["1"]["name"] == "due_first" and seen["1"]["values"][0].startswith("3: ")
    assert seen["2.2"]["times"] == 3 and seen["2.2"]["values"] == ["200", "50", "0"]
    assert [c["op"] for c in out["changes"]].count("create") == 2 and out["problem"] is None
    assert w.get("functions")["items"] == [] and float(_paid(w)[1]) == 0


def test_trying_says_where_it_stopped_and_what_came_before(w):  # noqa: F811
    s = {**OWES, "steps": [OWES["steps"][0], {"do": "calculate", "name": "bad", "start": fixed(1), "then": [{"op": "/", "value": fixed(0)}]}], "gives": {"kind": "number", "value": of("bad")}}
    out = _try(w, s, customer=w.ids["C1"])
    assert out["problem"] == "Step 2: It divides by zero" and [x["step"] for x in out["seen"]] == ["1"] and out["value"] is None


def test_records_and_a_single_one_come_out(w):  # noqa: F811
    rows = {"do": "records", "name": "rows", "type": "Invoice", "equal": [{"property": "state", "value": fixed("open")}], "by": "amount", "largest_first": True, "first": 2}
    s = {"name": "largest", "inputs": [{"name": "x", "kind": "number"}], "steps": [rows], "gives": {"type": "Invoice", "many": True, "value": of("rows")}}
    assert [r["id"] for r in _try(w, s, x=1)["records"]] == [w.ids["I3"], w.ids["I2"]]
    s = {**s, "steps": [{**rows, "one": True}], "gives": {"type": "Invoice", "value": of("rows")}}
    assert [r["id"] for r in _try(w, s, x=1)["records"]] == [w.ids["I3"]]
    none = {**rows, "one": True, "equal": [{"property": "state", "value": fixed("gone")}]}
    assert _try(w, {**s, "steps": [none]}, x=1)["records"] == []


def test_only_an_owner_tries_one_and_a_hidden_property_stops_it(w):  # noqa: F811
    editor = w.member("ed@example.com", "editor")
    _try(w, OWES, 403, editor, customer=w.ids["C1"])
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "owner"})
    assert "hidden from some members" in _try(w, SETTLE, customer=w.ids["C1"], received=5)["problem"]


def test_code_can_be_tried_the_same_way(w):  # noqa: F811
    code = "def owes(customer: Customer) -> number:\n    rows = customer.linked(Invoice)\n    n = 0\n    for r in rows:\n        n += r.amount\n    return n\n"
    out = w.call("POST", "functions/run", {"code": code, "inputs": {"customer": w.ids["C1"]}})
    assert float(out["value"]) == 600 and out["seen"][-1] == {"line": 5, "step": None, "name": "n", "times": 3, "values": ["100", "300", "600"]}


def test_a_draft_keeps_the_steps(w):  # noqa: F811
    draft = w.call("POST", "drafts", {"name": "Try steps"})["id"]
    _in(w, draft, "PUT", "functions", {"steps": OWES})
    assert w.get("functions")["items"] == []
    assert _in(w, draft, "GET", "functions")["items"][0]["steps"]["name"] == "owes"
    assert _in(w, draft, "POST", "functions/run", {"steps": OWES, "inputs": {"customer": w.ids["C1"]}})["problem"] is None


# --------------------------------------------------------------------------- a model
def test_a_step_asks_a_model_and_reads_the_parts_of_its_answer(model):  # noqa: F811
    model.allow()
    model.key()
    model.says = {"kind": "refund", "amount": 12}
    s = {"name": "wanted", "inputs": [{"name": "message", "kind": "text"}], "steps": [
        {"do": "ask_model", "name": "found", "question": "What is wanted?", "gives": {"kind": ["refund", "repair"], "amount": "number"}, "hand": [{"name": "text", "value": of("message")}]},
        {"do": "text", "name": "out", "text": "{found.kind}: {found.amount}"}], "gives": {"kind": "text", "value": of("out")}}
    out = _try(model, s, message="Give me my 12 back")
    assert out["value"] == "refund: 12" and out["seen"][0]["values"] == ["kind: refund, amount: 12"]
    _put(model, s)
    assert model.ask(message="Give me my 12 back")["value"] == "refund: 12" and len(model.asked) == 1
