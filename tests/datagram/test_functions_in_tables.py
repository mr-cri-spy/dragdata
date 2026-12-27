"""Functions in code inside the steps and checks of a table: cleaning steps, combined tables and checks."""
from __future__ import annotations

import pytest

from dragdata.datagram import code_functions as CF
from dragdata.datagram import small_python as P

from .test_combine import CUS, INV, Work
from .test_source_reading import WEB, Erp, erp  # noqa: F401  (a fixture)
from .test_sources import Work as Pulls

BAND = '''def band(amount: number | None) -> text:
    """Large, small or unknown."""
    if amount is None:
        return "unknown"
    return "large" if amount >= 300 else "small"
'''
OF_BAND = [{"given": [300], "gives": "large"}, {"given": [1], "gives": "small"}]
STEP = {"op": "calculate", "column": "band", "formula": "band(amount)"}


@pytest.fixture
def w(dg):
    dg.rt.worker.stop()
    return Work(dg)


@pytest.fixture
def p(dg):
    dg.rt.worker.stop()
    return Pulls(dg)


@pytest.fixture
def e(dg, erp, monkeypatch):  # noqa: F811
    return Erp(dg, erp, monkeypatch)


def put(w, code=BAND, examples=OF_BAND, replaces=0, expect=200):
    return w.call("PUT", "functions", {"code": code, "examples": examples, "replaces": replaces}, expect)


def bands(w, name="Bands"):
    return {r["data"]["invoice_id"]: r["data"]["band"] for r in w.table(name)[1]}


def of(w, name="band"):
    return next(f for f in w.call("GET", "functions")["items"] if f["name"] == name)


# --------------------------------------------------------------------------- combined tables
def test_a_combined_table_calls_it_and_follows_its_new_code(w):
    put(w)
    assert w.call("GET", "combined")["functions"] == [{"use": "band(amount)", "what": "Large, small or unknown."}]
    assert w.look(STEP)["steps"][0]["changed"] == 4
    w.make(STEP, name="Bands", every="change")
    assert bands(w) == {"I1": "large", "I2": "small", "I3": "large", "I4": "small"}
    assert of(w)["used_by"] == ["Bands (steps)"]
    put(w, BAND.replace("300", "301"), [{"given": [300], "gives": "small"}], replaces=1)
    assert w.run() == 1 and bands(w)["I3"] == "small"
    put(w, BAND.replace("300", "301"), [{"given": [299], "gives": "small"}], replaces=2)  # only another example
    assert w.run() == 0


def test_one_made_on_a_schedule_waits_for_it(w):
    put(w)
    w.make(STEP, name="Bands", every="day")
    put(w, BAND.replace("300", "301"), [{"given": [300], "gives": "small"}], replaces=1)
    assert w.run() == 0 and bands(w)["I3"] == "large"


def test_it_follows_a_function_behind_the_one_it_calls(w):
    put(w, "def edge(x: number) -> number:\n    return 300\n", [{"given": [1], "gives": 300}])
    put(w, BAND.replace(">= 300", ">= edge(amount)"))
    w.make(STEP, name="Bands", every="change")
    put(w, "def edge(x: number) -> number:\n    return 300 if x > 1 else 0\n", [{"given": [1], "gives": 0}], replaces=1, expect=409)
    put(w, "def edge(x: number) -> number:\n    return 300 if x != 40 else 10\n", [{"given": [40], "gives": 10}], replaces=1)
    assert w.run() == 1 and bands(w)["I4"] == "large"


def test_what_a_step_uses_keeps_its_kind_and_stays(w):
    put(w)
    w.make(STEP, name="Bands", every="change")
    said = put(w, BAND.replace("-> text", "-> yesno").replace('"unknown"', "None").replace('"large" if amount >= 300 else "small"', "amount > 3"),
               [{"given": [300], "gives": True}], replaces=1, expect=409)
    assert "Bands (steps) uses band" in said["detail"]
    assert "Bands (steps) uses band" in w.call("DELETE", "functions/band?version=1", expect=409)["detail"]


def test_the_same_row_gives_the_same_on_every_day(w):
    put(w, "def later(due: date) -> yesno:\n    return due < today()\n", [{"given": ["2020-01-01"], "gives": True}])
    put(w, "def twice(due: date) -> yesno:\n    return later(due)\n", [{"given": ["2020-01-01"], "gives": True}])
    assert w.call("GET", "combined")["functions"] == []
    for name in ("later", "twice"):
        step = {"op": "keep", "formula": f"{name}(due)"}
        assert f"{name} uses today()" in w.look(step, expect=422)["detail"]
        assert f"{name} uses today()" in w.call("POST", "combined", {"name": "X", "config": {"table": INV, "steps": [step]}}, 422)["detail"]
    put(w)
    w.make(STEP, name="Bands", every="change")
    said = put(w, BAND.replace("amount >= 300", 'amount >= today().year'), [{"given": [3000], "gives": "large"}], replaces=1, expect=409)
    assert "cannot use today()" in said["detail"]


def test_one_that_is_not_there_is_not_saved(w):
    said = w.call("POST", "combined", {"name": "X", "config": {"table": INV, "steps": [STEP]}}, 422)
    assert said["detail"] == "There is no function band here"
    w.make({"op": "keep", "formula": "amount > 0 and (amount < 9000 or not (empty(due)))"}, name="Plain")


def test_a_list_is_not_offered_and_not_written(w):
    put(w, "def two(x: number) -> list[number]:\n    return [x, x]\n", [{"given": [1], "gives": [1, 1]}])
    assert w.call("GET", "combined")["functions"] == []
    assert "a formula gives one value" in w.look({**STEP, "formula": "two(amount)"}, expect=422)["detail"]


def test_a_hidden_column_stays_hidden_through_it(w):
    put(w, '''def shout(x: text) -> text:
    return x.upper()
''', [{"given": ["a"], "gives": "A"}])
    from .test_combine import hide
    hide(w, "Customer", "phone")
    seen = w.look({"op": "calculate", "column": "loud", "formula": "shout(phone)"}, table=CUS)
    assert set(seen["hidden"]) == {"phone", "loud"}


def test_one_that_takes_too_long_stops_the_step(w, monkeypatch):
    put(w)
    short = P.Meter(3)
    monkeypatch.setattr(CF.P, "Meter", lambda: short)
    assert w.look(STEP, expect=422)["detail"] == "Step 1: The functions in code take too long on this many records"


# --------------------------------------------------------------------------- pulls and checks
def test_a_source_reads_everything_after_a_change(e):
    put(e, BAND.replace("300", "30"), [{"given": [30], "gives": "large"}])
    assert e.call("POST", f"sources/{e.sid}/reading/preview", {})["functions"][0]["use"] == "band(amount)"
    e.save(steps=[STEP])
    assert e.file()["I30"]["band"] == "large" and of(e)["used_by"] == ["Invoices (steps)"]
    e.now()
    assert e.read != [None]
    put(e, BAND.replace("300", "31"), [{"given": [30], "gives": "small"}], replaces=1)
    assert e.now()["status"] == "loaded" and e.read == [None]
    assert e.file()["I30"]["band"] == "small" and e.file()["I31"]["band"] == "large"


def test_a_check_calls_it(p):
    put(p, "def good(id: text) -> yesno:\n    return id.startswith(\"I\")\n", [{"given": ["I1"], "gives": True}])
    sid = p.add(config=WEB)
    p.pull(b"invoice_id,amount\nI1,10\nI2,20\n")
    rule = {"checks": [{"kind": "rule", "formula": "good(invoice_id)"}]}
    assert p.call("PUT", f"sources/{sid}/checks", rule)["results"][0]["ok"]
    assert p.call("GET", f"sources/{sid}/checks")["functions"][0]["use"] == "good(id)" and of(p, "good")["used_by"] == ["Invoices (checks)"]
    run = p.again(sid, b"invoice_id,amount\nI1,10\nX2,20\n")
    assert run["status"] == "held" and "1 of 2 rows that break the rule" in run["message"]
    p.call("PUT", f"sources/{sid}/checks", {"checks": []})
    p.call("DELETE", "functions/good?version=1")
    assert p.call("PUT", f"sources/{sid}/checks", rule, 422)


def test_a_check_on_an_uploaded_file_calls_it(w):
    put(w, "def good(id: text) -> yesno:\n    return id.startswith(\"I\")\n", [{"given": ["I1"], "gives": True}])
    ds = w.table("invoices")[0]["id"]
    w.call("PUT", f"datasets/{ds}/checks", {"checks": [{"kind": "rule", "formula": "good(invoice_id)"}]})
    assert of(w, "good")["used_by"] == ["invoices.csv (checks)"]
    w.dg.upload(w.ws, [("invoices.csv", b"invoice_id,customer_id,amount,due\nX1,C1,5,2026-01-05\n")])
    assert any(f["status"] == "HELD" for f in w.call("GET", "files")["items"])
