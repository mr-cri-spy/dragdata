"""Functions in code that work on a list: a value of each linked record."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from dragdata.datagram import db as T
from dragdata.datagram import small_python as P

from .test_calculated import _cmetric, _over, _put, _seen, far, links, w  # noqa: F401

# The oldest invoice is paid first. Two lists of the same records line up, so zip puts each date next to its amount.
OPEN = '''def still_open(dates: list[date], amounts: list[number], paid: number) -> text:
    """Which amounts are still open when the oldest is paid first."""
    out = []
    for day, amount in sorted(zip(dates, amounts)):
        covered = min(paid, amount)
        paid -= covered
        if amount > covered:
            out.append(str(amount - covered))
    return " + ".join(out)
'''
OPEN_GIVES = [{"given": [["2026-03-01", "2026-01-01"], [50, 100], 120], "gives": "30"}, {"given": [[], [], 5], "gives": None}]
COUNT = "def known(values: list[number | None]) -> number:\n    return len([v for v in values if v is not None])\n"
SPREAD = "def spread(values: list[number]) -> number:\n    values.append(0)\n    return max(values) - min(values) + len(values)\n"


def _code(at, code, examples, status=200):
    return at.call("PUT", "functions", {"code": code, "examples": examples, "replaces": 0}, status)


def test_it_goes_through_linked_records_in_order(links):  # noqa: F811
    _code(links, OPEN, OPEN_GIVES)
    _over(links, "still_open(list(Invoice, dueDate), list(Invoice, amount), 120)")
    got = _seen(links)
    assert (got["c1"]["owed"], got["c2"]["owed"], got["c3"]["owed"]) == ("180.5", None, None)


def test_a_blank_among_them(links):  # noqa: F811
    _code(links, COUNT, [{"given": [[1, None, 3]], "gives": 2}, {"given": [[]], "gives": 0}])
    _over(links, "known(list(Invoice, paid))")
    assert [_seen(links)[k]["owed"] for k in ("c1", "c2", "c3")] == [2, 0, 0]
    _code(links, SPREAD, [{"given": [[5, 7]], "gives": 10}, {"given": [[5, None]], "gives": None}])
    _over(links, "spread(list(Invoice, paid))")  # it does not say that it takes blanks, so one that is not known makes all unknown
    assert _seen(links)["c1"]["owed"] is not None and _seen(links)["c2"]["owed"] is None
    _over(links, "known(list(Invoice, amount, paid > 100))")  # not known whether it counts
    assert [_seen(links)[k]["owed"] for k in ("c1", "c2", "c3")] == [1, None, 0]


def test_each_call_gets_its_own_list(links):  # noqa: F811
    _code(links, SPREAD, [{"given": [[5, 7]], "gives": 10}])
    _over(links, "spread(list(Invoice, amount))")
    once = _seen(links)["c1"]["owed"]
    _over(links, "spread(list(Invoice, amount)) - spread(list(Invoice, amount))")
    assert once == 203 and _seen(links)["c1"]["owed"] == 0


def test_a_metric_now_and_on_a_past_day(links):  # noqa: F811
    _code(links, COUNT, [{"given": [[1]], "gives": 1}])
    _over(links, "known(list(Invoice, amount))")
    _cmetric(links)
    assert links.get("measures/all_owed")["result"]["value"] == 3
    assert links.get(f"measures/all_owed?on={T.now().date()}")["result"]["value"] == 3


def test_over_two_links(far):  # noqa: F811
    _code(far, COUNT, [{"given": [[1]], "gives": 1}])
    _put(far, "Invoice", "receipts", "known(list(Receipt, value))")
    _over(far, "total(Invoice, receipts)")
    assert _seen(far)["c1"]["owed"] == 3


@pytest.mark.parametrize("formula,why", [
    ("list(Invoice, amount)", "only be handed to a function in code"), ("first(list(Invoice, amount), 1)", "only be handed"),
    ("known(list(Invoice, amount) + 1)", "closing bracket"), ("known(list(Invoice))", "Write it as list"), ("known(amount)", "no property"),
    ("known(5)", "values of known is a list of number, and got a number"), ("known(list(Invoice, currency))", "got a list of text"),
    ("known(list(Invoice, empty))", "needs a value"), ("total(Invoice, known(list(Invoice, amount)))", "inside another")])
def test_what_a_list_is_not_for(links, formula, why):  # noqa: F811
    _code(links, COUNT, [{"given": [[1]], "gives": 1}])
    assert why in _over(links, formula, status=422)["detail"]


def test_renaming_and_its_name(links):  # noqa: F811
    _code(links, COUNT, [{"given": [[1]], "gives": 1}])
    _over(links, "known(list(Invoice, amount))")
    assert links.get("functions")["items"][0]["inputs"] == [{"name": "values", "kind": "list of number", "blank": True}]
    assert "stay of the same kind" in links.call("PUT", "functions", {
        "code": COUNT.replace("number | None", "text"), "examples": [{"given": [["a"]], "gives": 1}], "replaces": 1}, 409)["detail"]
    assert "cannot be the name" in _code(links, COUNT.replace("known", "list"), [{"given": [[1]], "gives": 1}], 422)["detail"]
    for given, why in ([[5], "has to be a list"], [[["x"]], "Each value of values in example 1 has to be a number"], [[[1] * 101], "up to 100"]):
        assert why in links.call("POST", "functions/try", {"code": COUNT, "examples": [{"given": given, "gives": 1}]}, 422)["detail"]
    one = COUNT.replace("list[number | None]", "number").replace("len([v for v in values if v is not None])", "1")
    assert "has to be one number" in links.call("POST", "functions/try", {"code": one, "examples": [{"given": [[1]], "gives": 1}]}, 422)["detail"]


def test_the_limits():
    f = P.read("def f(a: list[number], b: list[text]) -> number:\n    return len(zip(a, b))\n")
    assert f.call([[Decimal(1)], ("x",)], date(2026, 1, 1)) == 1 and f.call([[], []], date(2026, 1, 1)) == 0
    for a, b, why in ([[Decimal(1)] * 1001, [], "1,000 values, and there are 1,001"], [[], ["x" * 4001], "4,000 characters"], [[Decimal(1)], [], "as long as each other"]):
        with pytest.raises(P.CodeError, match=why):
            f.call([a, b], date(2026, 1, 1))


@pytest.mark.parametrize("line,why", [("sorted([[1, 2], [1]])", "same number"), ("sorted([[1, 2], [1, \"a\"]])", "no order"), ("zip([1], 2)", "needs lists"), ("sorted([1, [1]])", "no order")])
def test_rows_that_have_no_order(line, why):
    with pytest.raises(P.CodeError, match=why):
        P.read(f"def f(x: number) -> number:\n    return len({line})\n").call([Decimal(1)], date(2026, 1, 1))


@pytest.mark.parametrize("said", ["list", "list[list[number]]", "list[number, text]", "list[int]", "dict[number]", "list[number] | None"])
def test_kinds_that_do_not_exist(said):
    with pytest.raises(P.CodeError, match="Say what x is"):
        P.read(f"def f(x: {said}) -> number:\n    return 1\n")
