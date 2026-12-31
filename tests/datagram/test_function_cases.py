"""Cases that a function on records, or one that asks elsewhere, has to get right."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from . import test_by_function as base
from .conftest import says
from .test_asking import LATE
from .test_by_function import OWES, _code, _edit

w = base.w  # the workspace with customers, invoices and bookings


def _new(w, name="owes", status=200, client=None, **case):
    case["inputs"] = {k: w.ids.get(v, v) if isinstance(v, str) else v for k, v in case.get("inputs", {"customer": "C1"}).items()}
    return w.call("POST", f"functions/{name}/cases", case, status, client)


def _try(w, case, name="owes", version=None, status=200, client=None):
    return w.call("POST", f"functions/{name}/cases/{case['id']}/try" + (f"?version={version}" if version else ""), None, status, client)


def _list(w, name="owes"):
    return w.get(f"functions/{name}/cases")


def test_a_case_says_whether_the_function_is_right_and_which_version_was(w):
    _code(w, OWES)
    case = _new(w, gives=600)
    out = _try(w, case)
    assert (out["right"], out["value"], out["version"], out["problem"]) == (True, 600, 1, None)
    _code(w, OWES.replace("return ", "return 1 + "), replaces=1)
    assert _try(w, case)["right"] is False
    assert _try(w, case, version=1)["right"] is True
    got = _list(w)
    assert got["versions"] == [{"version": 2, "right": 0, "tried": 1}, {"version": 1, "right": 1, "tried": 1}]
    one = got["items"][0]
    assert one["titles"] == {w.ids["C1"]: one["titles"][w.ids["C1"]]} and one["titles"][w.ids["C1"]]
    assert {v: t["right"] for v, t in one["tries"].items()} == {"1": True, "2": False}
    _edit(w, "I1", "paid", 40)
    assert _try(w, case, version=1)["right"] is False  # the records are those of today
    assert _list(w)["versions"][1] == {"version": 1, "right": 0, "tried": 1}
    assert "no version 7" in _try(w, case, version=7, status=404)["detail"]


@pytest.mark.parametrize("case,right", [
    ({"how": "near", "gives": 590, "within": 10}, True), ({"how": "near", "gives": 589, "within": 10}, False),
    ({"how": "near", "gives": 600, "within": 0}, True), ({"gives": "600.00"}, True), ({"gives": None}, False)])
def test_a_number_can_be_near(w, case, right):
    _code(w, OWES)
    assert _try(w, _new(w, **case))["right"] is right


@pytest.mark.parametrize("how,titles,right", [
    ("same", ["I2", "I1"], True), ("same", ["i1", "I2"], True), ("same", ["I1"], False), ("has", ["I1"], True), ("has", ["I1", "I3"], False),
    ("same", ["I1", "I1"], False), ("same", [], False)])
def test_records_are_named_by_their_titles_in_any_order(w, how, titles, right):
    _code(w, LATE)
    case = _new(w, "late", inputs={"customer": "C1", "day": "2026-06-01"}, how=how, gives=titles)
    out = _try(w, case, "late")
    assert out["right"] is right and out["count"] == 2


def test_a_text_and_a_list_can_have_something_in_them(w):
    _code(w, 'def said(customer: Customer) -> text:\n    return f"Owes 130.5 since May, {customer.name}"\n')
    for gives, right in (("since may", True), ("130.5", True), ("30.5", False), ("130", False)):
        assert _try(w, _new(w, "said", how="has", gives=gives), "said")["right"] is right
    _code(w, "def amounts(customer: Customer) -> list[number | None]:\n    return [1, 2, 2, None]\n")
    for how, gives, right in (("same", [1, 2, 2, None], True), ("same", [2, 1, 2, None], False), ("has", [2, 1], True), ("has", [2, 2, 2], False), ("has", [1, 1], False)):
        assert _try(w, _new(w, "amounts", how=how, gives=gives), "amounts")["right"] is right


@pytest.mark.parametrize("case,why", [
    ({"gives": "much"}, "has to be a number"), ({"how": "near", "gives": 1}, "how far"), ({"gives": 1, "within": 2}, "how far"),
    ({"how": "has", "gives": 1}, "only a text or a list"), ({"how": "near", "within": 1}, "what it has to give"),
    ({"inputs": {}, "gives": 1}, "customer needs a value"), ({"inputs": {"customer": "I1"}, "gives": 1}, "and I1 is not"),
    ({"inputs": {"customer": "C1", "other": 1}, "gives": 1}, "no input other")])
def test_a_case_that_could_never_be_right_is_refused(w, case, why):
    _code(w, OWES)
    assert why in str(_new(w, status=422, **case)["detail"])


def test_a_text_of_spaces_says_nothing(w):
    _code(w, 'def said(customer: Customer) -> text:\n    return "hello"\n')
    assert "what it has to give" in str(_new(w, "said", status=422, how="has", gives="   ")["detail"])


def test_no_list_is_not_an_empty_one(w):
    _code(w, "def amounts(customer: Customer) -> list[number]:\n    return []\n")
    case = _new(w, "amounts", gives=[])
    assert _try(w, case, "amounts")["right"] is True
    _code(w, "def amounts(customer: Customer) -> list[number]:\n    return None\n", replaces=1)
    out = _try(w, case, "amounts")
    assert (out["right"], out["value"]) == (False, None)


def test_all_records_count_also_those_that_are_not_shown(w, monkeypatch):
    from dragdata.datagram import asking
    monkeypatch.setattr(asking, "MAX_SHOWN", 1)
    _code(w, LATE)
    outs = [_try(w, _new(w, "late", inputs={"customer": "C1", "day": "2026-06-01"}, how="has", gives=[t]), "late") for t in ("I1", "I2")]
    assert [(o["right"], len(o["records"]), o["count"]) for o in outs] == [(True, 1, 2)] * 2


def test_what_has_no_cases(w):
    _code(w, "def fee(a: number) -> number:\n    return a\n", examples=[{"given": [1], "gives": 1}])
    assert "its examples say" in _new(w, "fee", 422, inputs={"a": 1}, gives=1)["detail"]
    _code(w, base.SETTLE)
    w.call("GET", "functions/settle/cases", None, 422)
    w.call("GET", "functions/gone/cases", None, 404)


def test_a_problem_is_not_right_and_is_said(w):
    _code(w, 'def ratio(customer: Customer) -> number:\n    return 1 / 0\n')
    out = _try(w, _new(w, "ratio", gives=1), "ratio")
    assert out["right"] is False and out["problem"]
    _code(w, OWES)
    case = _new(w, gives=600)
    _code(w, OWES.replace("customer", "buyer"), replaces=1)
    assert "no input customer" in _try(w, case)["problem"]
    assert _try(w, case, version=1)["right"] is True


def test_a_changed_case_starts_again_and_a_deleted_one_is_gone(w):
    _code(w, OWES)
    case = _new(w, gives=1)
    _try(w, case)
    w.call("PUT", f"functions/owes/cases/{case['id']}", {"inputs": {"customer": w.ids["C1"]}, "gives": 600})
    assert _list(w)["versions"] == [{"version": 1, "right": 0, "tried": 0}]
    assert _try(w, case)["right"] is True
    w.call("DELETE", f"functions/owes/cases/{case['id']}")
    assert _list(w)["items"] == []
    for method, path in (("DELETE", ""), ("POST", "/try")):
        w.call(method, f"functions/owes/cases/{case['id']}{path}", None, 404)
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.function_case_tries)).all() == []


def test_cases_are_for_owners_and_for_none_from_whom_something_is_hidden(w):
    _code(w, OWES)
    case = _new(w, gives=600)
    editor = w.member("e@example.com", "editor")
    _new(w, status=403, client=editor, gives=1)
    _try(w, case, status=403, client=editor)
    w.call("GET", "functions/owes/cases", None, 403, editor)
    assert _try(w, case)["value"] == 600
    with w.dg.rt.engine.connect() as conn:  # what it gave is kept nowhere
        assert len(conn.execute(sa.select(T.function_case_tries)).all()) == 1
        assert not any(says("600", conn.execute(sa.select(t)).all()) for t in (T.function_case_tries, T.audit_events))


def test_at_most_so_many(w, monkeypatch):
    from dragdata.datagram import function_cases
    monkeypatch.setattr(function_cases, "MOST", 1)
    _code(w, OWES)
    _new(w, gives=1)
    assert "1 cases" in _new(w, status=409, gives=1)["detail"]
