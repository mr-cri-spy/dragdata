"""The small part of Python in which a workspace writes its functions: what it can do, and what it can never reach."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from dragdata.datagram import small_python as P

TODAY = date(2026, 12, 27)


def _f(lines: str, gives: str = "number", inputs: str = "x: number") -> P.Function:
    return P.read(f"def f({inputs}) -> {gives}:\n" + "\n".join("    " + s for s in lines.split("\n")))


def _run(lines: str, *values, gives: str = "number", inputs: str = "x: number"):
    return _f(lines, gives, inputs).call([Decimal(v) if isinstance(v, int) else v for v in values or (1,)], TODAY)


SLABS = """tax = 0
for start, end, rate in [[0, 1000, 0], [1000, 2000, 0.1], [2000, None, 0.2]]:
    if x > start:
        upto = x if end is None or x < end else end
        tax += (upto - start) * rate
return round(tax, 2)"""


@pytest.mark.parametrize("x,tax", [(500, "0"), (1500, "50"), (2500, "200")])
def test_what_a_formula_cannot_say(x, tax):
    """Rates by slab, with the numbers of a made-up table."""
    assert _run(SLABS, x) == Decimal(tax)


@pytest.mark.parametrize("lines,gives,want", [
    ("return 0.1 + 0.2", "number", Decimal("0.3")),
    ("return -7 // 2", "number", Decimal(-4)), ("return -7 % 3", "number", Decimal(2)), ("return 7 % -3", "number", Decimal(-2)),
    ("return 2 ** 10", "number", Decimal(1024)), ("return round(2.5)", "number", Decimal(3)), ("return floor(-1.5) + ceil(1.2)", "number", Decimal(0)),
    ("return sum([i for i in range(5) if i != x])", "number", Decimal(9)),
    ("i = 7\na = [i for i in range(3)]\nreturn i", "number", Decimal(7)),
    ("a = []\nwhile len(a) < 4:\n    a.append(len(a))\nreturn max(a) + min(5, 2)", "number", Decimal(5)),
    ("for i in range(9):\n    if i == 2:\n        continue\n    if i > 3:\n        break\n    x += i\nreturn x", "number", Decimal(5)),
    ("rates = {\"a\": 1, \"b\": 2}\nrates[\"c\"] = 3\nreturn rates[\"c\"] + rates.get(\"d\", 10)", "number", Decimal(13)),
    ("return date(2026, 2, 28) + x", "date", date(2026, 3, 1)), ("return (today() - date(\"2026-12-01\")) + today().month", "number", Decimal(38)),
    ("return f\"{x * 12345.675:,.2f} on {today()}\"", "text", "12,345.68 on 2026-12-27"),
    ("return \"-\".join(sorted(\"b a\".split()))[0:2].upper()", "text", "A-"),
    ("return 1 == True", "yesno", False), ("return 1 < x + 1 < 3 and not \"a\" in [\"b\"]", "yesno", True),
    ("return number(\"1,250\") + number(\"x\") if x > 5 else number(\"1,250\")", "number", Decimal(1250)),
    ("y = 0.1 ** 100\ny = y ** 100\nreturn str(y ** 99)", "text", "0"),  # its text was a million characters long
    ("return None", "number", None), ("if x > 5:\n    return 1", "number", None)])
def test_what_it_can_do(lines, gives, want):
    got = _run(lines, gives=gives) if "return None" not in lines else _run(lines + " if x else 1", gives=gives)
    assert got == want and type(got) is type(want)


@pytest.mark.parametrize("lines", [
    "import os\nreturn 1", "return __import__(\"os\")", "return x.__class__", "return x.__class__.__mro__[1]", "return eval(\"1\")", "return exec(\"1\")",
    "return open(\"/etc/passwd\")", "return (lambda: 1)()", "return getattr(x, \"real\")", "return \"{0.__class__}\".format(x)", "return f\"{x!r}\"",
    "return f\"{x:>99999999}\"", "try:\n    return 1\nexcept Exception:\n    return 2", "global x\nreturn 1", "def g():\n    return 1\nreturn g()", "return globals()",
    "class A:\n    pass\nreturn 1", "with x:\n    return 1", "return (y := 1)", "raise x", "yield 1\nreturn 1", "return [*[1]]", "return len(x=1)", "__a = 1\nreturn 1",
    "len = 1\nreturn 1", "return y", "del x\nreturn 1", "assert x\nreturn 1", "return x.real", "return x is 1", "return 1j", "return b\"a\"", "return x @ x", "break\nreturn 1",
    "x == 1\nreturn 1", "return 1e400", "for i in [1]:\n    pass\nelse:\n    pass\nreturn 1", "x = y = 1\nreturn 1", "return {**{}}", "return {1, 2}", "return max"])
def test_what_does_not_exist_for_it(lines):
    with pytest.raises(P.CodeError, match="Line "):
        _f(lines)


@pytest.mark.parametrize("lines,why", [
    ("while True:\n    x = x + 1\nreturn x", "more than 20,000 steps"), ("a = \"ab\"\nwhile x:\n    a = a + a\nreturn 1", "4,000 characters"),
    ("a = \"aa\"\nwhile x:\n    a = a.replace(\"a\", a)\nreturn 1", "4,000 characters"), ("a = [1]\nwhile x:\n    a = a + a\nreturn 1", "1,000 values"),
    ("a = [1]\nfor i in range(999):\n    a.append(1)\na.append(1)\nreturn 1", "1,000 values"), ("return len(range(10 ** 20))", "1,000 numbers"),
    ("a = {}\nwhile x:\n    a[len(a)] = 1\nreturn 1", "1,000 values"), ("while x:\n    x = x * x + 1\nreturn x", "too big"), ("return 10 ** 101", "from 0 to 100"),
    ("return x / 0", "divides by zero"), ("return x % 0", "divides by zero"), ("return \"a\" * 3", "does not work on a text and a number"),
    ("return x + None", "a number and nothing"), ("return [1][3]", "no place 3"), ("return {}[1]", "no '1' in it"), ("return [1] == [1]", "cannot be compared"),
    ("return \"a\" < 1", "have no order"), ("return \"a\"", "it is said to give a number"), ("return [1]", "it is said to give a number"),
    ("if x > 5:\n    y = 1\nreturn y", "y has no value here"), ("return date(2026, 12, 27) + 10 ** 20", "no such day"), ("return date(2026, 12, 27) + 0.5", "whole number"),
    ("a = [1]\na.append(a)\nreturn str(a)", "cannot be made a text"), ("a, b = [1]\nreturn a", "2 names need 2 values"), ("return x.year", "needs a date"),
    ("return \"a\".append(1)", "has no .append"), ("return sum([True])", "needs a number"), ("return min([])", "at least one")])
def test_it_ends_and_says_why(lines, why):
    with pytest.raises(P.CodeError, match=why):
        _run(lines)


def test_a_line_is_named():
    with pytest.raises(P.CodeError, match="^Line 3: It divides by zero"):
        _run("y = 0\nreturn x / y")


@pytest.mark.parametrize("text,why", [
    ("x = 1", "Write one function"), ("def f(x: number) -> number:\n    return 1\nprint(1)", "Write one function"), ("def f(x) -> number:\n    return 1", "Say what x is"),
    ("def f(x: int) -> number:\n    return 1", "Say what x is"), ("def f(x: number):\n    return 1", "Say what it gives"), ("def f() -> number:\n    return 1", "1 to 10 inputs"),
    ("def f(x: number = 1) -> number:\n    return 1", "plain inputs"), ("def f(*x) -> number:\n    return 1", "plain inputs"), ("@f\ndef f(x: number) -> number:\n    return 1", "plain inputs"),
    ("def F(x: number) -> number:\n    return 1", "cannot be the name"), ("def _f(x: number) -> number:\n    return 1", "cannot be the name"), ("def len(x: number) -> number:\n    return 1", "cannot be the name"),
    ("def f(x: number) -> number:\n    pass", "never gives a value"), ("def f(x: number) -> number:\nreturn 1", "not Python"), ("def f(x: number) -> number:\n    return " + "(" * 300 + "1" + ")" * 300, "not Python|inside"),
    ("def f(x: number) -> number:\n    return " + "-" * 60 + "1", "inside each other"), ("a\0b", "not Python"), ("async def f(x: number) -> number:\n    return 1", "Write one function")])
def test_what_is_not_a_function(text, why):
    with pytest.raises(P.CodeError, match=why):
        P.read(text)


def test_a_blank_is_not_a_zero():
    assert _f("return x + 1").call([None], TODAY) is None
    assert _f("return 0 if x is None else x", inputs="x: number | None").call([None], TODAY) == 0


def test_one_call_leaves_nothing_for_the_next():
    f = _f("a = [1]\na.append(x)\nreturn sum(a)")
    assert [f.call([Decimal(n)], TODAY) for n in (1, 2, 1)] == [2, 3, 2]


def test_all_calls_share_one_limit():
    f, meter = _f("return x"), P.Meter(50)
    f.call([Decimal(1)], TODAY, meter)
    with pytest.raises(P.TooMuch):
        for _ in range(5):
            f.call([Decimal(1)], TODAY, meter)


def test_a_very_small_number_that_is_handed_over():
    f = P.read("def f(x: number, a: list[number]) -> text:\n    return str(x) + str(a[0])\n")
    assert f.call([Decimal("1e-5120"), [Decimal("1e-5120")]], date(2026, 1, 1)) == "00"


def test_the_longest_name():
    P.read(f"def {'a' * 80}(x: number) -> number:\n    return x\n")
    with pytest.raises(P.CodeError, match="80 letters"):
        P.read(f"def {'a' * 81}(x: number) -> number:\n    return x\n")


def test_a_saved_function_named_find_can_still_be_called():
    old = {"find": P.read("def find(x: number) -> number:\n    return x + 1\n")}
    f = P.read("def f(x: number) -> number:\n    y = x * 2\n    return find(y) + find(5)\n", old)
    assert not f.on_records and f.call([Decimal(3)], date(2026, 1, 1), None, old) == 13
    assert P.read("def f(x: number) -> number:\n    return len(find(Invoice))\n", old).on_records
    with pytest.raises(P.CodeError, match="Write the name of the type"):
        P.read("def f(x: text) -> number:\n    return find(x)\n")


def test_exp_goes_as_far_down_as_any_number():
    assert _run("return exp(x)", -100) > 0 and _run("return exp(x)", -130) > 0
    assert _run("return exp(x)", -200) == 0 and _run("return exp(x)", -100000) == 0
