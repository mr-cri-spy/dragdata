"""A formula that hands its record to a function in code which reads other records."""
from __future__ import annotations

from datetime import date

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import formulas as F
from dragdata.datagram import linked as L
from dragdata.datagram import this_record as TR

from . import test_by_function as base
from .test_actions import _mcp
from .test_by_function import OWES, _code, _edit
from .test_past import Book, _day

w = base.w  # the workspace with customers, invoices and bookings: C1 owes 600, C2 owes 400, C3 has no invoice

NEXT = '''def next_due(customer: Customer, least: number) -> date | None:
    """When the next open invoice of at least this much is due."""
    days = [i.due for i in customer.linked(Invoice) if i.due and i.amount - i.paid >= least]
    return min(days) if days else None
'''
OWING = "def owing(customer: Customer) -> number:\n    return sum([i.amount - i.paid for i in customer.linked(Invoice)])\n"


def _put(w, formula, status=200, name="owed", about="Customer", client=None):
    return w.call("PUT", f"ontology/types/{w.types[about]['id']}/formulas", {"name": name, "formula": formula}, status, client)


def _try(w, formula, status=200, about="Customer"):
    return w.call("POST", f"ontology/types/{w.types[about]['id']}/formulas/preview", {"name": "tried", "formula": formula}, status)


def _all(w, name="owed", about="Customer"):
    """The formula for every record, in one go."""
    with w.dg.rt.engine.connect() as conn:
        t = F.target(conn, w.ws, w.types[about]["id"])
        today = date(2026, 6, 1)
        found = L.load(conn, w.ws, t.calculated, [name], today)
        return {r.key_value.upper(): t.calculated.values(r.properties, [name], today, found.of(r.id))[name] for r in conn.execute(
            sa.select(T.objects).where(T.objects.c.object_type_id == t.id, T.objects.c.workspace_id == w.ws))}


def _on(w, key, client=None):
    return {c["name"]: c for c in w.get(f"objects/{w.ids[key]}", client)["calculated"]}


def test_a_formula_uses_what_a_function_reads(w):
    _code(w, OWING)
    out = _try(w, "owing(this) / 2")
    assert (out["type"], out["looked_at"], out["empty"], out["why"]) == ("decimal", 3, 0, None)
    assert {x["type"]: x["properties"] for x in out["linked"]} == {"Invoice": ["amount", "paid"]}
    _put(w, "owing(this) / 2")
    assert _all(w) == {"C1": 300, "C2": 200, "C3": 0}
    seen = _on(w, "C1")["owed"]
    assert seen["value"] == 300 and seen["linked"] == [{"type": "Invoice", "records": 3}]
    _edit(w, "I1", "paid", 40)  # nothing is stored
    assert _on(w, "C1")["owed"]["value"] == 280


def test_with_other_values_and_other_formulas(w):
    _code(w, NEXT)
    _put(w, "next_due(this, 200)", name="next")
    _put(w, 'if(is_empty(next), "nothing", if(next < today(), "late", "fine"))', name="standing")
    assert _all(w, "next") == {"C1": "2026-03-01", "C2": "2026-01-01", "C3": None}
    assert _all(w, "standing") == {"C1": "late", "C2": "late", "C3": "nothing"}


def test_metrics_and_agents_read_it(w):
    _code(w, OWING)
    _put(w, "owing(this)")
    w.call("PUT", "measures", {"kind": "metric", "name": "all_owed", "title": "All owed", "object_type_id": w.type_id, "aggregate": "sum", "property": "owed",
                               "conditions": [{"property": "owed", "op": "gt", "value": 450}]})
    assert w.get("measures/all_owed")["result"]["value"] == 600
    out, error = _mcp(w)("datagram_sql", query='SELECT sum("owed") AS s FROM "Customer"')
    assert not error and "1000" in str(out)
    offered = {f["use"]: f for f in w.get("ontology")["formula_functions"]}
    assert offered["owing(this)"]["type"] == "Customer"


def test_an_invoice_reaches_its_customer_and_searches(w):
    _code(w, '''def share(invoice: Invoice, other: text) -> number | None:
    """What part of all that is open or held this invoice is."""
    same = find(Invoice, state=invoice.state)
    first = find(Invoice, invoiceId=other)
    if not invoice.linked(Customer) or not first:
        return None
    return invoice.amount / sum([i.amount for i in same])
'''.replace("invoiceId", w.types["Invoice"]["key_property"]))
    _put(w, 'round(share(this, "I2"), 2)', name="part", about="Invoice")
    many = _all(w, "part", "Invoice")
    assert many == {"I1": 0.17, "I2": 0.33, "I3": 0.5, "I4": 1}
    assert {k: _on(w, k)["part"]["value"] for k in many} == many  # a few records are searched another way
    _put(w, "total(Invoice, part)", name="parts")  # over a link, the formula of the invoice
    assert _all(w, "parts") == {"C1": 1, "C2": 1, "C3": 0}


def test_the_database_is_asked_once_for_all(w):
    _code(w, OWING)
    _put(w, "owing(this)")
    seen: list[str] = []

    def count(conn, cursor, statement, *_):
        seen.append(statement)
    sa.event.listen(w.dg.rt.engine, "before_cursor_execute", count)
    try:
        _all(w)
        few = len(seen)
        w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,due,paid,state\n" + b"".join(
            b"M%d,N%d,10,2026-01-01,0,open\n" % (n, n) for n in range(60)))])
        seen.clear()
        assert _all(w)["C1"] == 600
        assert len(seen) <= few
    finally:
        sa.event.remove(w.dg.rt.engine, "before_cursor_execute", count)


@pytest.mark.parametrize("formula, why", [
    ("this", "whole record"),
    ("owes(5, \"x\")", "Write this for the record itself"),
    ("owes(this)", "takes 2 values, not 1"),
    ("owes(this, 5)", "state of owes is a text"),
    ("count(Invoice, owes(this, state) > 0)", "Give Invoice a formula with it"),
    ("abs(this)", "whole record"),
    ("settle(this, 5)", "gives changes"),
    ("theirs(this)", "a formula needs a value"),
])
def test_what_is_refused(w, formula, why):
    _code(w, OWES)
    _code(w)
    _code(w, "def theirs(c: Customer) -> list[Invoice]:\n    return c.linked(Invoice)\n")
    assert why in _put(w, formula, 422)["detail"]


def test_a_record_of_another_type_is_refused(w):
    _code(w, OWING)
    assert "is a Customer record, and got a Invoice record" in _put(w, "owing(this)", 422, about="Invoice")["detail"]


def test_a_property_that_only_a_run_names(w):
    """The code has to tell what it reads, as that decides who may see the answer."""
    _code(w, "def odd(c: Customer, name: text) -> text | None:\n    return c[name]\n")
    out = _try(w, 'odd(this, "city")')
    assert out["empty"] == 3 and 'has to name city itself, as in record["city"]' in out["why"]
    _code(w, 'def even(c: Customer, name: text) -> text | None:\n    city = c["city"]\n    return c[name]\n')
    assert _try(w, 'even(this, "city")')["empty"] == 0


def test_why_it_cannot_go_on(w):
    _code(w, "def odds(c: Customer) -> number:\n    return 1 / len(c.linked(Invoice))\n")
    out = _try(w, "odds(this)")
    assert out["empty"] == 1 and "Line 2" in out["why"]


def test_what_is_hidden_stays_hidden(w):
    _code(w, OWING)
    _put(w, "owing(this)")
    viewer = w.member("viewer@example.com", "viewer")
    assert _on(w, "C1", viewer)["owed"]["value"] == 600
    w.call("PUT", f"ontology/types/{w.types['Invoice']['id']}/visibility", {"property": "paid", "visible_to": "editor"})
    assert "owed" not in _on(w, "C1", viewer) and _on(w, "C1")["owed"]["value"] == 600


def test_someone_who_sees_only_some_records(w):
    _code(w, OWING)
    _put(w, "owing(this)")
    viewer = w.member("viewer@example.com", "viewer")
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "viewer@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.type_id, "property": None, "values": []}], "measures": []})
    assert "owed" not in _on(w, "C1", viewer)


def test_a_function_that_a_formula_uses_keeps_working(w):
    _code(w, OWING)
    _put(w, "owing(this)")
    assert "Customer.owed uses owing" in w.call("DELETE", "functions/owing?version=1", None, 409)["detail"]
    assert "same kind" in _code(w, "def owing(c: Customer) -> text:\n    return c.city\n", 409, 1)["detail"]
    out = _code(w, OWING.replace("Invoice)", "Booking)"), 409, 1)
    assert "Customer.owed uses it and would stop working" in out["detail"]
    _code(w, OWING.replace("i.amount - i.paid", "i.amount * 2"), 200, 1)
    assert _all(w)["C1"] == 1200


def test_too_many_records_say_so(w, monkeypatch):
    _code(w, OWING)
    _put(w, "owing(this)")
    monkeypatch.setattr(TR, "MAX_HELD", 3)
    with pytest.raises(F.ActionError, match="more than 3"):
        _all(w)


def test_steps_are_shared(w, monkeypatch):
    from dragdata.datagram import small_python as P
    _code(w, OWING)
    _put(w, "owing(this)")
    monkeypatch.setattr(P.Meter.__init__, "__defaults__", (60,))
    with pytest.raises(P.TooMuch):
        _all(w)


def test_a_past_day_uses_the_records_of_that_day(dg):
    from datetime import timedelta
    c = Book(dg)
    c.dg, c.since = dg, T.now() - timedelta(days=400)
    c.rows("invoices.csv", "invoice_id,customer_id,amount,status\nI1,C1,100,open\nI2,C1,200,open\nI3,C2,50,open\n")
    c.inv = next(t for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    c.settle(20)
    c.edit("i2", "amount", 500)
    c.settle(10)
    _code(c, "def mine(c: Customer) -> number:\n    rows = find(Invoice, status=\"open\")\n"
             "    return sum([i.amount for i in c.linked(Invoice)]) / sum([i.amount for i in rows])\n")
    c.call("PUT", f"ontology/types/{c.type_id}/formulas", {"name": "part", "formula": "round(mine(this) * 100, 0)"})
    c.call("PUT", "measures", {"kind": "metric", "name": "biggest", "title": "Biggest part", "object_type_id": c.type_id, "aggregate": "max", "property": "part"})
    got = {p["on"]: p["value"] for p in c.get("measures/biggest/history?days=30")["points"]}
    assert (got[_day(12)], got[_day(5)], got[_day(0)]) == (86, 92, 92)
