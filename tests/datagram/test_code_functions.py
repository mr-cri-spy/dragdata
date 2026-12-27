"""Functions written in code: saved with examples, kept by version, and called by formulas."""
from __future__ import annotations

import json

import pytest

from .test_action_formulas import INVOICES, _look, _save
from .test_actions import Client, _mcp

FEE = '''def late_fee(amount: number, days: number | None) -> number:
    """What a late payer owes on top."""
    if days is None or days <= 0:
        return 0
    fee = 0
    for upto, rate in [[30, 0.01], [90, 0.02]]:
        if days > upto:
            fee = amount * rate
    return round(fee, 2)
'''
GOOD = [{"given": [100, 31], "gives": 1}, {"given": [100, 91], "gives": 2}, {"given": [100, None], "gives": 0}, {"given": [None, 5], "gives": None}]


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", INVOICES)])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    c.inv = next(t["id"] for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    return c


def _put(w, code=FEE, examples=GOOD, replaces=0, status=200, client=None):
    return w.call("PUT", "functions", {"code": code, "examples": examples, "replaces": replaces}, status, client)


def _formula(w, text, name="fee", status=200):
    return w.call("PUT", f"ontology/types/{w.inv}/formulas", {"name": name, "formula": text}, status)


def _value(w, key, name="fee"):
    return next(c["value"] for c in w.get(f"objects/{w.ids[key]}")["calculated"] if c["name"] == name)


def test_a_formula_calls_it(w):
    assert _put(w) == {"name": "late_fee", "version": 1}
    _formula(w, "late_fee(amount, 95)")
    assert [_value(w, k) for k in ("I1", "I2", "I3")] == [2, 5.01, None]
    _formula(w, "fee * 2", "twice")
    assert _value(w, "I2", "twice") == 10.02
    assert {"use": "late_fee(amount, days)", "what": "What a late payer owes on top."} in w.get("ontology")["formula_functions"]
    item = w.get("functions")["items"][0]
    assert item["used_by"] == ["Invoice.fee"] and item["inputs"][1] == {"name": "days", "kind": "number", "blank": True} and item["version"] == 1


def test_a_metric_adds_it_up(w):
    _put(w)
    _formula(w, "late_fee(amount, 95)")
    w.call("PUT", "measures", {"kind": "metric", "name": "fees", "title": "Fees", "object_type_id": w.inv, "aggregate": "sum", "property": "fee"})
    assert w.get("measures/fees")["result"]["value"] == 7.01


def test_an_action_uses_it(w):
    _put(w)
    _save(w, checks=[], lookups=[{"name": "after", "formula": "late_fee(amount, discount)",
                                  "inputs": [{"name": "amount", "property": "amount"}, {"name": "discount", "parameter": "discount"}]}])
    assert _look(w, discount=40)["items"][0]["value"] == 1
    assert w.get("functions")["items"][0]["used_by"] == ["Give a discount"]
    assert "uses late_fee" in w.call("DELETE", "functions/late_fee?version=1", None, 409)["detail"]


def test_every_example_has_to_come_out(w):
    assert "at least one example" in _put(w, examples=[], status=422)["detail"]
    assert _put(w, examples=[*GOOD, {"given": [100, 31], "gives": 3}], status=422)["detail"] == "Example 5: it gives 1, and not what the example says"
    assert "has 1 values" in _put(w, examples=[{"given": [100], "gives": 3}], status=422)["detail"]
    assert "has to be a number" in _put(w, examples=[{"given": ["a lot", 1], "gives": 3}], status=422)["detail"]
    tried = w.call("POST", "functions/try", {"code": FEE.replace("amount * rate", "amount / 0"), "examples": GOOD})
    assert tried["examples"][0] == {"gives": None, "problem": "Line 8: It divides by zero", "right": False} and tried["examples"][2]["right"]
    assert "import cannot be used" in w.call("POST", "functions/try", {"code": FEE.replace("fee = 0", "import os"), "examples": []}, 422)["detail"]
    assert w.get("functions")["items"] == []


def test_an_example_can_name_its_day(w):
    code = "def age(born: date) -> number:\n    return (today() - born) // 365\n"
    _put(w, code, [{"given": ["2020-01-01"], "gives": 5, "today": "2025-06-01"}])


def test_what_goes_in_and_comes_out_stays_the_same_while_it_is_used(w):
    _put(w)
    _formula(w, "late_fee(amount, 95)")
    other = FEE.replace("days: number | None", "days: number | None, extra: number")
    assert "Invoice.fee uses late_fee" in _put(w, other, [{"given": [100, 31, 0], "gives": 1}], 1, 409)["detail"]
    assert "uses late_fee" in w.call("DELETE", "functions/late_fee?version=1", None, 409)["detail"]
    assert _put(w, FEE.replace("0.02", "0.03"), [{"given": [100, 91], "gives": 3}], 1)["version"] == 2
    assert _value(w, "I1") == 3
    earlier = w.get("functions")["items"][0]["earlier"]
    assert [v["version"] for v in earlier] == [1] and earlier[0]["code"] == FEE


def test_nobody_overwrites_what_they_have_not_seen(w):
    _put(w)
    assert "already a function" in _put(w, status=409)["detail"]
    _put(w, replaces=1)
    assert "since you opened it" in _put(w, replaces=1, status=409)["detail"]
    w.call("DELETE", "functions/late_fee?version=2")
    assert w.get("functions")["items"] == []
    assert "since you opened it" in _put(w, replaces=2, status=409)["detail"]
    assert _put(w)["version"] == 4  # the deletion is the third
    assert w.call("DELETE", "functions/other?version=1", None, 404)


def test_a_name_of_a_formula_function_stays_that(w):
    for name in ("concat", "total", "empty"):
        assert "Give yours another name" in _put(w, f"def {name}(a: number) -> number:\n    return a\n", [{"given": [1], "gives": 1}], status=409)["detail"]


@pytest.mark.parametrize("text,why", [("late_fee(amount)", "takes 2 values, not 1"), ("late_fee(note, 1)", "amount of late_fee is a number, and got a text"),
                                      ("early_fee(amount)", "There is no function 'early_fee'")])
def test_a_formula_that_calls_it_wrongly(w, text, why):
    _put(w)
    assert why in _formula(w, text, status=422)["detail"]


def test_who_may_not_see_what_goes_in_does_not_see_what_comes_out(w):
    _put(w)
    _formula(w, "late_fee(amount, 95)")
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "amount", "visible_to": "owner"})
    assert _value(w, "I1") == 2
    tool = _mcp(w)
    got, failed = tool("datagram_get_object", object_id=w.ids["I1"])
    assert not failed and "calculated" in got and '"fee"' not in json.dumps(got)
    seen, _ = tool("datagram_ontology")
    assert seen["functions_in_code"] == [{"use": "late_fee(amount, days)", "what": "What a late payer owes on top."}]


def test_too_much_stops_the_page_and_is_no_wrong_total(w, monkeypatch):
    from dragdata.datagram import small_python as P
    _put(w)
    _formula(w, "late_fee(amount, 95)")
    w.call("PUT", "measures", {"kind": "metric", "name": "fees", "title": "Fees", "object_type_id": w.inv, "aggregate": "sum", "property": "fee"})
    monkeypatch.setattr(P.Meter.__init__, "__defaults__", (60,))
    m = w.get("measures/fees")
    assert m["result"] is None and "too long" in m["problem"]
    monkeypatch.setattr(P.Meter.__init__, "__defaults__", (5,))
    assert "too long" in w.call("GET", f"objects/{w.ids['I1']}", None, 409)["detail"]


def test_only_an_owner_writes_code(w):
    editor, viewer = w.member("ed@example.com", "editor"), w.member("vi@example.com", "viewer")
    _put(w, status=403, client=editor)
    w.call("POST", "functions/try", {"code": FEE, "examples": GOOD}, 403, editor)
    _put(w)
    w.call("DELETE", "functions/late_fee?version=1", None, 403, editor)
    assert w.get("functions", viewer)["items"][0]["code"] == FEE
    w.call("PUT", f"ontology/types/{w.inv}/formulas", {"name": "fee", "formula": "late_fee(amount, 95)"}, client=editor)


def test_all_parts_and_days_of_one_answer_share_the_steps(w, monkeypatch):
    from dragdata.datagram import measures as M
    from dragdata.datagram import small_python as P
    _put(w)
    _formula(w, "late_fee(amount, 95)")
    made, real = [], P.Meter
    monkeypatch.setattr(P, "Meter", lambda: made.append(real()) or made[-1])
    fees = {"kind": "metric", "title": "Fees", "object_type_id": w.inv, "aggregate": "sum", "property": "fee"}
    w.call("PUT", "measures", {**fees, "name": "fees"})
    w.call("PUT", "measures", {**fees, "name": "share", "over": "fees"})
    d = M.MeasureDefinition(**fees, name="share", over="fees")
    with w.dg.rt.engine.connect() as conn:
        for work in (lambda: M.current(conn, w.ws, d, M.EVERYTHING), lambda: M.history(conn, w.ws, "share", M.EVERYTHING)):
            made.clear()
            work()
            assert len(made) == 1 and made[0].left < P.STEPS_TOGETHER - 100
    with w.dg.rt.engine.connect() as conn:  # and the next answer starts again
        made.clear()
        M.current(conn, w.ws, d, M.EVERYTHING)
    assert len(made) == 1


def test_deleting_what_someone_changed_since(w):
    _put(w)
    _put(w, replaces=1)
    assert "since you opened" in w.call("DELETE", "functions/late_fee?version=1", None, 409)["detail"]
    w.call("DELETE", "functions/late_fee", None, 422)
    w.call("DELETE", "functions/late_fee?version=2")


def test_a_long_number_in_an_example(w):
    same = "def same(x: number) -> number:\n    return x\n"
    _put(w, same, [{"given": ["1000000000000000000000"], "gives": "1000000000000000000000"}])
    assert "not what the example says" in _put(w, same, [{"given": ["1000000000000000000000"], "gives": "1000000000000000000001"}], 1, 422)["detail"]


def test_a_formula_waits_for_a_change_of_a_function(w):
    """On SQLite too: whoever looks who uses a function already holds the one place to write."""
    from dragdata.datagram import code_functions as CF
    for hold in (lambda c: CF._lock(c, w.ws), lambda c: CF.hold(c, w.ws, ["late_fee(amount, 1)"])):
        with w.dg.rt.engine.begin() as conn:
            hold(conn)
            if conn.dialect.name == "sqlite":
                assert conn.connection.dbapi_connection.in_transaction
