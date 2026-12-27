"""What must be true of the rows of a source before they replace the earlier ones."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from dragdata.datagram import source_checks as K

from .test_sources import Work

HEAD = "invoice_id,customer_id,amount,status,updated_on\n"
GOOD = (HEAD + "I1,C1,10,open,2026-01-05\nI2,C1,20,paid,2026-02-13\nI3,C2,30,Open,2026-03-20\nI4,C2,40,paid,2026-04-01\n").encode()
FILLED = {"kind": "filled", "column": "customer_id"}


@pytest.fixture
def w(dg):
    return Work(dg)


@pytest.fixture
def sid(w):
    sid = w.add()
    w.pull(GOOD)
    return sid


def _save(w, sid, *checks, status=200, client=None):
    return w.call("PUT", f"sources/{sid}/checks", {"checks": list(checks)}, status, client)


def _editor(w):
    client = w.dg.new_user("e@example.com")
    w.call("POST", "members", {"email": "e@example.com", "role": "editor"})
    return client


def _say(check: dict, text: str, today=date(2026, 4, 10), judged_on: str = GOOD.decode()) -> str:
    def table(t):
        lines = [x.split(",") for x in t.strip().split("\n")]
        return SimpleNamespace(columns=lines[0], rows=[dict(zip(lines[0], x)) for x in lines[1:]], locations=[{"row": i} for i in range(2, len(lines) + 1)])
    columns, rows, _ = K.cells(table(judged_on))
    got = K.run(K.CHECKS.validate_python([check]), *K.cells(table(text)), K.kinds_of(columns, rows), today)[0]
    assert got["ok"] == (not got["message"])
    return got["message"]


# --------------------------------------------------------------------------- what each one finds
@pytest.mark.parametrize("check, row, said", [
    (FILLED, "I5,,1,open,2026-04-02", "1 of 5 rows without customer_id"),
    (FILLED, "I5,n/a,1,open,2026-04-02", "1 of 5 rows without customer_id"),
    ({**FILLED, "allow": 20}, "I5,,1,open,2026-04-02", ""),
    ({"kind": "unique", "columns": ["invoice_id"]}, "I1 ,C1,1,open,2026-04-02", "1 of 5 rows with the same invoice_id as an earlier row"),
    ({"kind": "unique", "columns": ["invoice_id", "customer_id"]}, "I1,C9,1,open,2026-04-02", ""),
    ({"kind": "one_of", "column": "status", "values": ["open", "paid"]}, "I5,C1,1,void,2026-04-02", "1 of 5 rows where status is not one of open, paid"),
    ({"kind": "one_of", "column": "status", "values": ["open", "paid"]}, "I5,C1,1,,2026-04-02", ""),
    ({"kind": "rule", "formula": "amount >= 0"}, "I5,C1,-1,open,2026-04-02", "1 of 5 rows that break the rule amount >= 0"),
    ({"kind": "rule", "formula": "amount >= 0"}, "I5,C1,,open,2026-04-02", ""),  # an empty cell is for "filled"
    ({"kind": "rule", "formula": "amount >= 0"}, "I5,C1,ten,open,2026-04-02", "1 of 5 rows that break the rule amount >= 0"),
    ({"kind": "recent", "column": "updated_on", "days": 7}, "I5,C1,1,open,2026-04-03", ""),
    ({"kind": "recent", "column": "updated_on", "days": 7}, "I5,C1,1,open,2026-04-02", "The newest updated_on is 8 days ago, and at most 7 are expected"),
    ({"kind": "count", "least": 6}, "I5,C1,1,open,2026-04-02", "There are 5 rows, and at least 6 are expected"),
    ({"kind": "count", "least": 5, "most": 5}, "I5,C1,1,open,2026-04-02", "")])
def test_each_check(check, row, said):
    assert _say(check, GOOD.decode() + row) == said


def test_a_column_that_turned_into_text_breaks_its_check():
    text = HEAD + "I1,C1,ten,open,x\nI2,C1,twenty,paid,y\n"
    assert _say({"kind": "rule", "formula": "amount > 0"}, text) == "2 of 2 rows that break the rule amount > 0"
    assert _say({"kind": "recent", "column": "updated_on", "days": 7}, text) == "No date in updated_on can be read"
    assert _say({"kind": "rule", "formula": "amount > 0"}, "invoice_id\nI1\n") and "no column 'customer_id'" in _say(FILLED, "invoice_id\nI1\n")


# --------------------------------------------------------------------------- what a pull does with them
def test_a_broken_check_keeps_the_earlier_data(w, sid):
    before = w.keys()
    assert _save(w, sid, FILLED, {"kind": "unique", "columns": ["invoice_id"]})["results"][0]["ok"]
    bad = GOOD + b"I5,,50,open,2026-04-02\nI6,,50,open,2026-04-02\n"
    run = w.again(sid, bad)
    assert run["status"] == "held" and run["message"] == "2 of 6 rows without customer_id" and w.keys() == before
    s = w.source(sid)
    assert (s["checks"]["count"], s["checks"]["broken"]) == (2, 1)
    # An owner can let that one pull in. It still says what was wrong.
    run = w.again(sid, bad, accept_changes=True)
    assert run["status"] == "loaded" and run["message"] == "Loaded although a check failed: 2 of 6 rows without customer_id" and "i6" in w.keys()
    assert w.again(sid, bad + b"I7,,1,open,2026-04-02\n")["status"] == "held"
    assert w.again(sid, GOOD)["status"] == "loaded" and w.source(sid)["checks"]["broken"] == 0
    _save(w, sid)
    assert w.source(sid)["checks"] is None and w.again(sid, bad)["status"] == "loaded"


def test_one_that_only_warns_lets_the_pull_in(w, sid):
    _save(w, sid, {**FILLED, "then": "warn"})
    run = w.again(sid, GOOD + b"I5,,50,open,2026-04-02\n")
    assert run["status"] == "loaded" and run["message"] == "1 of 5 rows without customer_id" and "i5" in w.keys()


def test_what_follows_the_table_waits_too(w, sid):
    _save(w, sid, FILLED)
    made = w.call("POST", "combined", {"name": "Open invoices", "config": {"kind": "tables", "table": {"file": "Invoices.csv"}, "steps": [
        {"op": "keep", "formula": "amount > 15"}]}})["id"]
    assert w.pull(b"") == made and w.last(made)["rows"] == 3
    assert w.again(sid, GOOD + b"I5,,50,open,2026-04-02\n")["status"] == "held"
    assert w.pull(b"") is None  # nothing new to make it from
    # It can have checks of its own.
    _save(w, made, {"kind": "rule", "formula": "amount < 45"})
    assert w.again(sid, GOOD + b"I5,C1,50,open,2026-04-02\n")["status"] == "loaded" and w.pull(b"") == made
    assert w.last(made)["status"] == "held" and w.last(made)["message"] == "1 of 4 rows that break the rule amount < 45"


# --------------------------------------------------------------------------- owners are told
def test_owners_get_a_note_when_a_pull_needs_a_look(w, sid):
    def notes(client=None):
        return w.call("GET", "notices", client=client)["items"]
    editor = _editor(w)
    _save(w, sid, FILLED, {"kind": "count", "most": 5, "then": "warn"})
    bad = GOOD + b"I5,,50,open,2026-04-02\n"
    w.again(sid, bad)
    assert [(n["title"], n["text"], n["place"], n["read"]) for n in notes()] == [
        ("Invoices was held", "1 of 5 rows without customer_id. The earlier data is still in use.", "integrations", False)]
    w.again(sid, bad)
    assert notes()[0]["count"] == 1 and notes(editor) == []  # still held: said once
    more = GOOD + b"I5,C1,50,open,2026-04-02\nI6,C1,50,open,2026-04-02\n"
    w.again(sid, more)
    assert notes()[0]["title"] == "Invoices: a check found something" and "at most 5" in notes()[0]["text"]
    w.again(sid, more)
    assert notes()[0]["count"] == 2
    w.again(sid, RuntimeError("x"))
    assert notes()[0]["title"] == "Invoices could not be read"
    w.call("DELETE", f"sources/{sid}")
    assert notes() == []


# --------------------------------------------------------------------------- defining them
@pytest.mark.parametrize("check, why", [
    ({"kind": "filled", "column": "nothing"}, "Check 1: There is no column 'nothing'"),
    ({"kind": "rule", "formula": "amount"}, "Check 1: It must give yes or no"),
    ({"kind": "rule", "formula": "amount >"}, "Check 1"),
    ({"kind": "recent", "column": "status", "days": 3}, "status does not hold dates"),
    ({"kind": "count"}, "at least or at most"),
    ({"kind": "count", "least": 5, "most": 2}, "the least is more than the most")])
def test_one_that_cannot_be_done_is_refused(w, sid, check, why):
    assert why in str(_save(w, sid, check, status=422)["detail"])


def test_only_owners_and_only_after_a_first_pull(w):
    sid = w.add()
    assert "Pull this source once first" in _save(w, sid, FILLED, status=422)["detail"]
    w.pull(GOOD)
    editor = _editor(w)
    _save(w, sid, FILLED, status=403, client=editor)
    w.call("GET", f"sources/{sid}/checks", expect=403, client=editor)


def test_checks_are_suggested_from_what_is_there(w):
    sid = w.add()
    w.pull((HEAD + "".join(f"I{i},C{i % 3},{i},{'open' if i % 2 else 'paid'},2026-01-05\n" for i in range(30))).encode())
    d = w.call("GET", f"sources/{sid}/checks")
    assert d["rows"] == 30 and {"name": "amount", "kind": "number"} in d["columns"]
    assert d["suggested"] == [{"kind": "filled", "column": "invoice_id"}, {"kind": "unique", "columns": ["invoice_id"]}, {"kind": "filled", "column": "customer_id"},
                              {"kind": "rule", "formula": "amount >= 0"}, {"kind": "one_of", "column": "status", "values": ["open", "paid"]}]
    assert all(r["ok"] for r in w.call("POST", f"sources/{sid}/checks/preview", {"checks": d["suggested"]})["results"])
