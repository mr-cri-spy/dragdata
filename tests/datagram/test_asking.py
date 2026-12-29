"""A question that a function in code answers, for a person or an agent, without an action."""
from __future__ import annotations

import json

import pytest

from dragdata.datagram import asking

from . import test_by_function as base
from .test_actions import _mcp
from .test_by_function import OWES, SETTLE, _code, _edit

w = base.w  # the workspace with customers, invoices and bookings

LATE = '''def late(customer: Customer, day: date | None) -> list[Invoice]:
    """The open invoices that were due before a day, the largest first."""
    rows = [i for i in customer.linked(Invoice) if i.due and i.due < (day or today()) and i.paid < i.amount]
    return sorted(rows, key=lambda i: i.amount, reverse=True)
'''


def _ask(w, name, status=200, client=None, **inputs):
    return w.call("POST", f"functions/{name}/ask", {"inputs": inputs}, status, client)


def test_a_value_with_what_it_was_made_from(w):
    _code(w, OWES)
    out = _ask(w, "owes", customer=w.ids["C1"])
    assert (out["value"], out["records"], out["gives"], out["today"]) == (600, None, "number", None)
    assert out["looked_at"]["count"] == 4
    assert {(r["type"], r["id"]) for r in out["looked_at"]["records"]} == {("Customer", w.ids["C1"]), *(("Invoice", w.ids[k]) for k in ("I1", "I2", "I3"))}
    assert _ask(w, "owes", customer=w.ids["C1"], state="held")["value"] == 0
    _edit(w, "I1", "paid", 40)
    assert _ask(w, "owes", customer=w.ids["C1"])["value"] == 560


def test_a_list_of_records(w):
    _code(w, LATE)
    out = _ask(w, "late", customer=w.ids["C1"], day="2026-06-01")
    assert out["value"] is None and out["gives"] == "list of Invoice record"
    assert [r["id"] for r in out["records"]] == [w.ids["I2"], w.ids["I1"]] and out["records"][0]["type"] == "Invoice"
    assert out["today"]  # it can depend on the day
    assert _ask(w, "late", customer=w.ids["C1"], day="2026-01-01")["records"] == []


def test_one_record_or_none(w):
    _code(w, 'def biggest(state: text) -> Invoice | None:\n    rows = sorted(find(Invoice, state=state), key=lambda i: i.amount, reverse=True)\n'
             "    if rows:\n        return rows[0]\n    return None\n")
    assert [r["id"] for r in _ask(w, "biggest", state="open")["records"]] == [w.ids["I3"]]
    assert _ask(w, "biggest", state="gone")["records"] == []


def test_one_that_works_on_values_alone(w):
    _code(w, "def fee(amounts: list[number], rate: number) -> number:\n    return round(sum(amounts) * rate, 2)\n", examples=[{"given": [[1], 1], "gives": 1}])
    out = _ask(w, "fee", amounts=[100, "50.5"], rate=0.1)
    assert out["value"] == 15.05 and out["looked_at"] == {"count": 0, "records": []}
    _code(w, "def big(x: number) -> number:\n    return x * 10\n", examples=[{"given": [1], "gives": 10}])
    assert _ask(w, "big", x=9007199254740993)["value"] == "90071992547409930"  # a browser would round it


@pytest.mark.parametrize("inputs, status, why", [
    ({}, 422, "customer needs a value"),
    ({"customer": "obj_gone"}, 404, "not there any more"),
    ({"customer": 5}, 422, "has to be the id"),
    ({"customer": "I1"}, 422, "customer is a Customer record, and I1 is not"),
    ({"customer": "C1", "day": "soon"}, 422, "day has to be a date"),
    ({"customer": "C1", "when": "2026-01-01"}, 422, "no input when"),
])
def test_what_is_refused(w, inputs, status, why):
    _code(w, LATE)
    assert why in _ask(w, "late", status, **{k: w.ids.get(v, v) for k, v in inputs.items()})["detail"]


def test_what_cannot_be_asked(w):
    _code(w)
    assert "only an action can run it" in _ask(w, "settle", 422, customer=w.ids["C1"], received=5)["detail"]
    assert "no function" in _ask(w, "gone", 404)["detail"]
    _code(w, "def odd(customer: Customer) -> list[Invoice]:\n    return [customer]\n")
    assert "Asha Traders, which is a Customer" in _ask(w, "odd", 409, customer=w.ids["C1"])["detail"]
    _code(w, "def mixed(customer: Customer) -> list[Invoice]:\n    return [5]\n")
    assert "a list with a number in it" in _ask(w, "mixed", 409, customer=w.ids["C1"])["detail"]
    _code(w, "def slow(customer: Customer) -> number:\n    while True:\n        pass\n    return 1\n")
    assert "more than 200,000 steps" in _ask(w, "slow", 409, customer=w.ids["C1"])["detail"]


def test_what_is_refused_on_saving(w):
    assert "There is no type of record called Bill" in _code(w, "def f(c: Customer) -> list[Bill]:\n    return []\n", 422)["detail"]
    assert _code(w, "def f(c: Customer) -> list[Invoice]:\n    delete(c)\n    return []\n", 422)["detail"]
    _code(w, LATE)
    assert "gives a list of Invoice record, and a formula needs a value" in w.call("PUT", f"ontology/types/{w.type_id}/formulas", {"name": "x", "formula": "late(1, 2)"}, 422)["detail"]
    assert "no other function can call it" in _code(w, "def g(x: number) -> number:\n    return late(x, x)\n", 422)["detail"]


def test_it_reads_as_the_one_who_asks(w):
    _code(w, OWES)
    viewer = w.member("viewer@example.com", "viewer")
    assert _ask(w, "owes", client=viewer, customer=w.ids["C1"])["value"] == 600
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "editor"})
    assert "paid of Invoice is hidden from you" in _ask(w, "owes", 409, viewer, customer=w.ids["C1"])["detail"]
    assert _ask(w, "owes", customer=w.ids["C1"])["value"] == 600  # an owner sees it
    out, error = _mcp(w)("datagram_function", name="owes", inputs={"customer": w.ids["C1"]})
    assert error and "hidden from you" in str(out)


def test_only_for_members_who_see_every_record(w):
    _code(w, OWES)
    viewer = w.member("viewer@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "viewer@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.type_id, "property": None, "values": []}], "measures": []})
    _ask(w, "owes", 403, viewer, customer=w.ids["C1"])
    stranger = w.dg.new_user("stranger@example.com")
    _ask(w, "owes", 404, stranger, customer=w.ids["C1"])


def test_an_agent_asks(w):
    _code(w, LATE)
    _code(w, SETTLE)
    call = _mcp(w)
    [f] = call("datagram_function")[0]["functions"]  # the one that changes records belongs to an action
    assert (f["name"], f["gives"], [i["kind"] for i in f["inputs"]]) == ("late", "list of Invoice record", ["Customer record", "date"])
    out, error = call("datagram_function", name="late", inputs={"customer": w.ids["C1"], "day": "2026-06-01"})
    assert not error and [r["title"] for r in out["records"]] == ["I2", "I1"]
    assert call("datagram_function", name="late", inputs={"customer": {"id": 1}})[1]


def test_the_page_knows_which_records_to_offer(w):
    _code(w, LATE)
    [f] = w.get("functions")["items"]
    assert [i.get("object_type_id") for i in f["inputs"]] == [w.type_id, None] and f["on_records"] and f["problem"] is None


# --------------------------------------------------------------------------- on a dashboard
def _board(w, *tiles, status=200, name="Money"):
    return w.call("POST", "dashboards", {"name": name, "tiles": list(tiles)}, status)


def _shown(w, did, client=None, **q):
    return w.get(f"dashboards/{did}?" + "&".join(f"{k}={v}" for k, v in q.items()), client)["tiles"]


def test_a_tile_follows_the_chosen_record(w):
    _code(w, OWES)
    _code(w, LATE)
    some = {"kind": "list", "object_type_id": w.type_id}
    owes = {"kind": "function", "function": "owes", "follows": w.type_id, "takes": "customer", "inputs": {"state": "open"}}
    did = _board(w, some, owes, {**owes, "function": "late", "inputs": {"day": "2026-06-01"}, "rows": 1})["id"]
    assert _shown(w, did)[1]["waits_for"] == "Customer"
    of = json.dumps({w.type_id: w.ids["C1"]})
    _, a, b = _shown(w, did, of=of)
    assert (a["said"]["value"], a["said"]["looked_at"]["count"], a["asked"]) == (600, 4, "owes(customer, state)")
    assert [r["title"] for r in b["said"]["records"]] == ["I2"] and b["said"]["total"] == 2
    assert "not on a past day" in _shown(w, did, of=of, on="2020-01-01")[1]["problem"]
    assert "Money (dashboard) uses owes" in w.call("DELETE", "functions/owes?version=1", status=409)["detail"]
    [used] = [u for u in w.get(f"ontology/types/{w.types['Invoice']['id']}/usage")["used_by"] if u["kind"] == "dashboard"]
    assert {"amount", "paid"} <= {r["property"] for r in used["reads"] if "function in code" in r["how"]}
    viewer = w.member("viewer@example.com", "viewer")
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "editor"})
    [_, a, _] = _shown(w, did, viewer, of=of)
    assert "hidden from you" in a["problem"] and "said" not in a


def test_tiles_that_cannot_work_are_refused(w):
    _code(w, OWES)
    _code(w)
    _code(w, "def fee(amount: number) -> number:\n    return amount * 2\n", examples=[{"given": [1], "gives": 2}])
    some = {"kind": "list", "object_type_id": w.type_id}
    good = {"kind": "function", "function": "owes", "follows": w.type_id, "takes": "customer"}
    for bad, why in (({**good, "function": "gone"}, "no function"), ({**good, "function": "settle"}, "only an action"), ({**good, "takes": "state"}, "is a text, and not a Customer"),
                     ({**good, "takes": None, "follows": None}, "has to be the chosen record"), ({**good, "inputs": {"other": 1}}, "no input other"),
                     ({**good, "query": "sq_1"}, "only a tile"), ({"kind": "function", "function": "fee"}, "needs a value"),
                     ({"kind": "function", "function": "fee", "inputs": {"amount": "x"}}, "has to be a number"), ({"kind": "function"}, "choose a function")):
        assert why in json.dumps(_board(w, some, bad, status=404 if why == "no function" else 422)["detail"]), why
    fee = {"kind": "function", "function": "fee", "inputs": {"amount": 4}}
    _board(w, *[fee] * 5, status=422)
    did = _board(w, *[fee] * 4)["id"]
    assert [t["said"]["value"] for t in _shown(w, did)] == [8] * 4


@pytest.mark.parametrize("value", ["0", "False", '""'])
def test_a_wrong_value_that_counts_as_nothing_is_still_wrong(w, value):
    _code(w, f"def days(c: Customer) -> list[date]:\n    return [{value}]\n")
    assert "said to give a list of date" in _ask(w, "days", 409, c=w.ids["C1"])["detail"]


def test_one_answer_is_about_one_moment(w, monkeypatch):
    """Someone changes an invoice while it is worked out: the answer is about before, and not half of each."""
    _code(w, OWES)
    ready, first = asking.CF.ready, []

    def and_then_an_edit(conn, ws):
        out = ready(conn, ws)
        if not first:
            first.append(1)
            _edit(w, "I1", "paid", 40)
        return out
    monkeypatch.setattr(asking.CF, "ready", and_then_an_edit)
    assert _ask(w, "owes", customer=w.ids["C1"])["value"] == 600
    assert first and _ask(w, "owes", customer=w.ids["C1"])["value"] == 560
