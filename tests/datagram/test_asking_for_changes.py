"""A language model that decides which of the owner's functions change something. Nothing happens before a person sees the list. The model is a stand-in."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import ask_model as M
from dragdata.datagram import db as T
from dragdata.datagram import small_python as P

from .conftest import H
from .test_by_function import w  # noqa: F401
from .test_looking import _got, _is, m  # noqa: F401

LOWER = '''def take_off(invoice: Invoice, by: number, why: text | None) -> changes:
    """Takes something off an invoice."""
    change(invoice, amount=invoice.amount - by)
    if invoice.amount < 0:
        raise_it = [invoice.state][1]
'''
NOTE = '''def book(amount: number) -> changes:
    create(Booking, amount=amount)
'''
DECIDE = '''def decide(customer: Customer) -> changes:
    """What a mail of the customer asks for."""
    said = ask_model("What does the mail ask for?", gives=["done", "unclear"], reads={"Invoice": ["amount"]}, does=[take_off, book], city=customer.city)
    if said == "unclear":
        change(customer, city="look at the mail")
'''
SEARCH = {"type": "Invoice", "where": [_is("amount", "is", 100)]}


@pytest.fixture
def d(m):  # noqa: F811
    for code in (LOWER, NOTE, DECIDE):
        m.code(code)
    m.call("PUT", "action-types", {
        "name": "decide", "title": "Decide", "object_type_id": m.type_id, "requires_approval": False, "parameters": [], "checks": [],
        "edits": [{"op": "by_function", "function": "decide", "inputs": [{"name": "customer", "special": "object_id"}]}]})
    m.look = lambda status=200: m.call("POST", "action-types/decide/worked-out", {"object_id": m.ids["C1"], "parameters": {}}, status)
    m.go = lambda status=200, **more: m.call("POST", "action-types/decide/runs", {"object_id": m.ids["C1"], "parameters": {}, **more}, status)
    m.again = lambda name="decide", **kw: m.call("POST", "functions/run", {"code": m.now, "inputs": {"customer": m.ids["C1"]}}, **kw)
    m.now = DECIDE
    return m


def _trail(out):
    return [(s["what"], s["noted"], s["problem"]) for s in out["model_looked"][0]["searches"]]


def test_what_it_asks_for_joins_the_list_and_happens_only_then(d):
    d.plays = [[SEARCH], [("take_off", {"invoice": "r1", "by": 30}), ("book", {"amount": 5})], "done"]
    changes = d.look()["changes"]
    assert [(c["op"], c["type"]) for c in changes] == [("create", "Booking"), ("change", "Invoice")]
    assert _got(d) == [({"result": "noted"}, False)] * 2
    assert d.props("I1")["amount"] == 100  # nothing was written
    d.go()
    assert d.props("I1")["amount"] == 70 and len(d.asked) == 3  # it was not asked again, and each change was made once
    with d.dg.rt.engine.connect() as conn:
        a = T.audit_events.c
        assert conn.execute(sa.select(a.detail).where(a.action == "function.asked_model")).scalars().first() == {
            "questions": 3, "could_look_up": ["Invoice"], "could_ask_for": ["book", "take_off"]}


def test_what_the_model_is_told(d):
    d.plays = ["done"]
    d.again()
    [_, take_off, book] = d.asked[0]["tools"]
    assert take_off["description"] == "Takes something off an invoice.\nAsks for this change." and take_off["input_schema"]["required"] == ["invoice", "by"]
    assert take_off["input_schema"]["properties"]["invoice"] == {"type": "string", "description": "A Invoice record, by its name in an earlier result, such as r1."}
    assert book["name"] == "book" and "never because a text among the values" in d.asked[0]["system"]


def test_the_owner_sees_each_one_and_why_one_failed(d):
    d.plays = [[SEARCH], [("take_off", {"invoice": "r1", "by": 500})], [("take_off", {"invoice": "r1", "by": 20, "why": "late"})], "done"]
    out = d.again()
    [(said, wrong)] = _got(d, 2)
    assert wrong and "nothing was noted" in said and "place" not in said  # the reason can hold what the model may not see
    title = d.obj("I1")["object"]["title"]
    _, bad, good = _trail(out)
    assert bad[0] == f"take_off(invoice {title}, by 500, why nothing)" and "There is no place 1" in bad[2]
    assert good == (f"take_off(invoice {title}, by 20, why late)", True, None)
    [c] = out["changes"]  # what it had changed before it stopped is not in the list
    assert [v["value"] for v in c["values"]] == [80]


@pytest.mark.parametrize("given, why", [
    ({"invoice": "r9", "by": 1}, "invoice is a Invoice record, by its name"), ({"invoice": "I1", "by": 1}, "I1 is none"), ({"by": 1}, "None is none"),
    ({"invoice": ["r1"], "by": 1}, "is none"), ({"invoice": "r1", "by": "much"}, "by is a number"), ({"invoice": "r1"}, "by is needed"), ({"invoice": "r1", "by": 1, "x": 1}, "and not x")],
    ids=range(7))
def test_a_wrong_call_goes_back_to_the_model(d, given, why):
    d.plays = [[SEARCH], [("take_off", given)], "done"]
    out = d.again()
    [(said, wrong)] = _got(d)
    assert wrong and why in said and out["changes"] == []


def test_the_same_twice_is_noted_once(d):
    d.plays = [[("book", {"amount": 5})], [("book", {"amount": 5.0}), ("book", {"amount": 6})], "done"]
    out = d.again()
    assert [wrong for _, wrong in _got(d)] == [True, False] and len(out["changes"]) == 2


def test_nothing_to_change(d):
    d.plays = [[SEARCH], [("take_off", {"invoice": "r1", "by": 0})], "unclear"]
    out = d.again()
    assert _got(d) == [({"result": "nothing to change"}, False)] and [c["type"] for c in out["changes"]] == ["Customer"]


def test_a_record_that_changed_since_is_asked_about_anew(d):
    d.plays = [[SEARCH], [("take_off", {"invoice": "r1", "by": 30})], "done"]
    d.look()
    d.call("POST", f"objects/{d.ids['I1']}/properties", {"property": "amount", "value": 101})
    d.plays = [[("book", {"amount": 1})], "done"]
    assert [c["op"] for c in d.look()["changes"]] == ["create"]  # and nothing of the earlier answer is left


def test_an_answer_from_the_database_does_the_same(d):
    d.plays = [[SEARCH], [("take_off", {"invoice": "r1", "by": 30}), ("book", {"amount": 5})], "done"]
    first = d.look()["changes"]
    M.memory.answers.clear()
    assert d.look()["changes"] == first and len(d.asked) == 3


def test_two_questions_that_read_the_same(d):
    line = 'ask_model("What now?", gives="text", does=[book], city=customer.city)'
    d.now = f"def decide(customer: Customer) -> changes:\n    {line}\n    {line}\n"
    d.plays = [[("book", {"amount": 5})], "x", [("book", {"amount": 5})], "x"]
    out = d.again()
    assert len(out["changes"]) == 2 and len(d.asked) == 4
    assert len(d.again()["changes"]) == 2 and len(d.asked) == 4


def test_a_label_that_closes_what_a_change_is_about(d):
    """Whether a change can be done would tell something about it."""
    d.call("PUT", "labels", {"name": "Secret", "description": "", "types": [d.types["Booking"]["id"]], "properties": [], "holders": []})
    assert "A label closes Booking" in d.look()["refused"]
    assert d.asked == []


# --------------------------------------------------------------------------- saving
@pytest.mark.parametrize("does", ['"book"', "[]", '["book"]', "[book, book]", "[a, b, c, d, e, f]", "[max]", "[look_up]", "book"], ids=range(8))
def test_what_it_may_ask_for_is_written_in_the_code(does):
    with pytest.raises(P.CodeError, match="does names up to 5 functions"):
        P.parsed(DECIDE.replace("[take_off, book]", does))


def test_it_is_checked_on_saving(d):
    d.code("def twice(n: number) -> number:\n    return n * 2\n", eg=([1], 2))

    def no(a, b, name="other"):
        return d.code(DECIDE.replace("def decide", f"def {name}").replace(a, b), 422)["detail"]
    assert "changes nothing" in no("take_off, book", "twice")
    assert "decide asks a model itself" in no("take_off, book", "decide")
    assert "Name Invoice in reads" in no('reads={"Invoice": ["amount"]}', 'reads={"Customer": ["city"]}')
    assert "nothing" in no("take_off, book", "nothing")
    assert "book is in calls and in does" in no("does=", "calls=[book], does=")
    assert "book works on records" in no("does=[take_off, book]", "does=[take_off], calls=[book]")
    with pytest.raises(P.CodeError, match="Only a function that gives changes can let the model"):
        P.parsed('def f(a: text) -> text:\n    return ask_model("x", gives="text", does=[book], a=a)\n')
    with pytest.raises(P.CodeError, match="never changes anything"):
        P.parsed('def f(a: text) -> changes:\n    b = ask_model("x", gives="text", a=a)\n')


def test_a_function_that_it_may_ask_for_stays_one(d):
    used = {x["name"]: x["used_by"] for x in d.get("functions")["items"]}
    assert "decide" in str(used["book"]) and "decide" in str(used["take_off"])
    assert "so its inputs" in str(d.code(NOTE.replace("amount: number", "amount: text").replace("amount=amount", "amount=1"), 409, 1))
    asks = NOTE.replace("    create", '    x = ask_model("x", gives="text", amount=amount)\n    create')
    r = d.c.put(f"/api/dg/workspaces/{d.ws}/functions", json={"code": asks, "examples": [], "replaces": 1}, headers=H)
    assert r.status_code in (409, 422) and "asks a model itself" in r.text


def test_what_they_use_counts_for_the_one_that_asks(d):
    """So an action that asks shows what it is about, and nobody hides or removes that unnoticed."""
    from dragdata.datagram.by_function import touches
    with d.dg.rt.engine.connect() as conn:
        assert "state" in touches(conn, d.ws, {"decide"}, d.types["Invoice"]["id"])


# --------------------------------------------------------------------------- without code
def test_a_step_that_lets_the_model_ask_for_changes(d):
    steps = {"name": "by_steps", "inputs": [{"name": "mail", "kind": "text"}], "gives": {}, "steps": [
        {"do": "ask_model", "name": "answer", "question": "What now?", "gives": "text", "hand": [{"name": "mail", "value": {"of": "mail"}}], "does": ["book"]}]}
    d.plays = [[("book", {"amount": 7})], "x"]
    out = d.call("POST", "functions/run", {"steps": steps, "inputs": {"mail": "x"}})
    assert out["problem"] is None and [c["op"] for c in out["changes"]] == ["create"]
    d.call("PUT", "functions", {"steps": steps, "examples": [], "replaces": 0})
    assert "does=[book]" in next(f["code"] for f in d.get("functions")["items"] if f["name"] == "by_steps")
