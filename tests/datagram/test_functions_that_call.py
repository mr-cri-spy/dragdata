"""A function in code that calls another one of the workspace."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from dragdata.datagram import small_python as P

from .test_code_functions import _formula, _value, w  # noqa: F401

RATE = "def rate(days: number | None) -> number:\n    if days is None:\n        return 0\n    return 0.01 if days < 60 else 0.02\n"
FEE = "def fee(amount: number, days: number | None) -> number:\n    return amount * rate(days)\n"
RATES, FEES = [{"given": [10], "gives": 0.01}, {"given": [60], "gives": 0.02}], [{"given": [100, 10], "gives": 1}, {"given": [100, None], "gives": 0}]


def _put(at, code, examples, replaces=0, status=200):
    return at.call("PUT", "functions", {"code": code, "examples": examples, "replaces": replaces}, status)


def _both(at):
    _put(at, RATE, RATES)
    _put(at, FEE, FEES)


def test_one_calls_the_other(w):  # noqa: F811
    assert "rate cannot be called" in _put(w, FEE, FEES, status=422)["detail"]
    _both(w)
    _formula(w, "fee(amount, 95)", "late")
    assert [_value(w, k, "late") for k in ("I1", "I2", "I3")] == [2, 5.01, None]
    items = {i["name"]: i for i in w.get("functions")["items"]}
    assert items["rate"]["used_by"] == ["fee (function)"] and items["fee"]["used_by"] == ["Invoice.late"] and items["fee"]["problem"] is None


def test_a_change_is_tried_on_those_that_call_it(w):  # noqa: F811
    _both(w)
    assert "fee (function) uses rate" in w.call("DELETE", "functions/rate?version=1", None, 409)["detail"]
    assert "stay of the same kind" in _put(w, RATE.replace("number:", "text:").replace("0.01 if days < 60 else 0.02", "\"a\"").replace("return 0\n", "return \"b\"\n"),
                                           [{"given": [1], "gives": "a"}], 1, 409)["detail"]
    dearer = _put(w, RATE.replace("0.01", "0.03"), [{"given": [10], "gives": 0.03}], 1, 409)["detail"]
    assert dearer == "fee calls rate, and would no longer give what its examples say. Example 1: it gives 3, and not what the example says"
    _put(w, RATE.replace("0.02", "0.05"), [{"given": [60], "gives": 0.05}], 1)
    _formula(w, "fee(amount, 95)", "late")
    assert _value(w, "I1", "late") == 5


def test_not_in_a_circle(w):  # noqa: F811
    _both(w)
    circle = RATE.replace("return 0\n", "return fee(1, 1)\n")
    assert _put(w, circle, RATES, 1, 422)["detail"] == "Line 3: fee calls rate, so the two would go on calling each other"
    assert "cannot call itself" in _put(w, RATE.replace("return 0\n", "return rate(1)\n"), RATES, 1, 422)["detail"]
    assert "cannot call itself" in w.call("POST", "functions/try", {"code": RATE.replace("return 0\n", "return rate(1)\n"), "examples": []}, 422)["detail"]
    assert "takes 1 value, not 2" in _put(w, FEE.replace("rate(days)", "rate(days, 1)"), FEES, 1, 422)["detail"]


def test_one_whose_function_cannot_be_read_needs_attention(w, monkeypatch):  # noqa: F811
    _both(w)
    _formula(w, "fee(amount, 95)", "late")
    real = P.parsed
    monkeypatch.setattr(P, "parsed", lambda text: real(text if "def rate" not in text else "import os"))
    items = {i["name"]: i for i in w.get("functions")["items"]}
    assert items["rate"]["problem"] and "rate cannot be called" in items["fee"]["problem"]
    assert not [c for c in w.get(f"objects/{w.ids['I1']}")["calculated"] if c["name"] == "late"]


def _with(others, code):
    known = {}
    for text in others:
        f = P.read(text, known)
        known[f.name] = f
    return P.read(code, known), known


def _call(others, body, x=1):
    f, known = _with(others, f"def f(x: number) -> number:\n    {body}\n")
    return f.call([Decimal(x)], date(2026, 1, 1), None, known)


def test_what_goes_over(monkeypatch):
    total = "def total(a: list[number]) -> number:\n    a.append(1)\n    return sum(a)\n"
    assert _call([total], "a = [x, 2]\n    return total(a) + len(a)") == 6  # the list of the one that calls stays as it is
    assert _call([RATE], "return 1 if rate(None) == 0 else 2") == 1
    for body, why in (("return rate(\"a\")", "Line 2: days of rate is a number, and got a text"), ("return total([1, \"a\"])", "list of number, and got a text in it"),
                      ("return total(1)", "list of number, and got a number"), ("return half(x)", "Line 2: half stopped. Line 2: It divides by zero")):
        with pytest.raises(P.CodeError, match=why):
            _call([RATE, total, "def half(x: number) -> number:\n    return x / 0\n"], body)
    slow = "def slow(x: number) -> number:\n    for i in range(900):\n        x += 1\n    return x\n"
    with pytest.raises(P.CodeError, match="more than 20,000 steps"):  # all of them share the steps of one call
        _call([slow], "for i in range(900):\n        x = slow(x)\n    return x")


def test_how_deep():
    chain = ["def f1(x: number) -> number:\n    return x\n"] + [f"def f{n}(x: number) -> number:\n    return f{n - 1}(x) + 1\n" for n in range(2, 6)]
    assert _call(chain[:4], "return f4(x)") == 4
    with pytest.raises(P.CodeError, match="6 functions deep, and 5 is the most"):
        _call(chain, "return f5(x)")


def test_many_parts_inside_each_other_in_each():
    deep = lambda name, inner: f"def {name}(x: number) -> number:\n    return {'(1 + ' * 36}{inner}{')' * 36}\n"  # noqa: E731
    assert _call([deep("f1", "x"), deep("f2", "f1(x)"), deep("f3", "f2(x)"), deep("f4", "f3(x)")], "return f4(x)") == 145


def test_an_example_with_a_day_is_tried_again(w):  # noqa: F811
    _both(w)
    _put(w, "def since(d: date) -> number:\n    return (today() - d) * rate(1) * 100\n", [{"given": ["2026-01-01"], "gives": 9, "today": "2026-01-10"}])
    _put(w, RATE.replace("0.02", "0.05"), [{"given": [60], "gives": 0.05}], 1)
