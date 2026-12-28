"""Metrics whose result is a date, splits per hour and in steps of one width, and splits by a value of a linked record."""
from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from dragdata.datagram import formulas as F
from dragdata.datagram import linked as L
from dragdata.datagram import measures as M
from dragdata.datagram import splits

from .test_actions import Client

INVOICES = """invoice_id,customer_id,amount,status,due_date,sent_at
I1,C1,100,open,2026-04-01,2026-04-01T09:15:00
I2,C1,50,paid,2026-04-04,2026-04-01T09:59:59
I3,C2,30,open,2026-04-30,2026-04-01T12:00:00
I4,C3,-7,open,2026-05-01,2026-04-02T00:30:00
I5,C9,120.5,paid,,
"""
CUSTOMERS = """customer_id,customer_name,region
C1,Asha,West
C2,Ravi,South
C3,Meera,west
"""


@pytest.fixture
def b(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", INVOICES.encode())])
    dg.upload(c.ws, [("customers.csv", CUSTOMERS.encode())])
    types = c.get("ontology")["object_types"]
    c.inv, c.cust = (next(t for t in types if t["name"] == n) for n in ("Invoice", "Customer"))
    kinds = {p["name"]: p["type"] for p in c.inv["properties"]}
    assert (kinds["dueDate"], kinds["sentAt"], kinds["amount"]) == ("date", "datetime", "decimal")
    return c


def _put(b, status=200, **over):
    return b.call("PUT", "measures", {"kind": "metric", "name": "due", "title": "When due", "object_type_id": b.inv["id"],
                                      "aggregate": "min", "property": "dueDate", **over}, status)


def _result(b, name="due"):
    return b.get(f"measures/{name}")["result"]


def _groups(b, name="due"):
    return [(g["group"], g["value"]) for g in _result(b, name)["groups"]]


def _formula(b, t, name, text, status=200):
    return b.call("PUT", f"ontology/types/{t['id']}/formulas", {"name": name, "formula": text}, status)


@pytest.mark.parametrize("over, want", [
    ({"aggregate": "min"}, "2026-04-01"), ({"aggregate": "max"}, "2026-05-01"),
    ({"aggregate": "avg"}, "2026-04-17"),  # 1, 4, 30 and 31 days into April: 16.5
    ({"aggregate": "percentile", "percentile": 50}, "2026-04-17"),
    ({"aggregate": "max", "property": "sentAt"}, "2026-04-02T00:30:00"),
    ({"aggregate": "avg", "property": "sentAt", "conditions": [{"property": "status", "op": "eq", "value": "open"}]}, "2026-04-01T15:15:00")])
def test_a_metric_can_be_a_date(b, over, want):
    _put(b, **over)
    r = _result(b)
    assert r["value"] == want and r["objects_used"] == 4 - ("conditions" in over) and r["warning"] is None
    points = b.get("measures/due/history?days=30")["points"]
    assert points[-1]["value"] == want


def test_a_date_for_each_group(b):
    _put(b, aggregate="max", group_by="status")
    assert dict(_groups(b)) == {"open": "2026-05-01", "paid": "2026-04-04"}
    _put(b, aggregate="max", group_by="amount", group_bands=[0, 60])
    assert _groups(b) == [("under 0", "2026-05-01"), ("0 to under 60", "2026-04-30"), ("60 or more", "2026-04-01")]


def test_a_date_does_not_mix_with_numbers(b):
    _put(b)
    assert "gives a date" in str(_put(b, 422, name="late", title="Late", aggregate="count", property=None, over="due"))
    _put(b, name="all", title="All", aggregate="count", property=None)
    assert "gives a date" in str(_put(b, 422, minus=["all"]))


def test_a_date_that_cannot_be_read_is_left_out(b):
    b.dg.upload(b.ws, [("more.csv", b"invoice_id,due_date\nI6,soon\n")])
    _put(b, aggregate="max")
    r = _result(b)
    assert r["value"] == "2026-05-01" and sum(r["left_out"].values()) >= 1


def test_per_hour(b):
    _put(b, aggregate="count", property=None, group_by="sentAt", group_every="hour")
    got = _groups(b)
    assert got[:4] == [("2026-04-01 09:00", 2), ("2026-04-01 10:00", 0), ("2026-04-01 11:00", 0), ("2026-04-01 12:00", 1)]
    assert got[-2:] == [("2026-04-02 00:00", 1), (None, 1)] and len(got) == 17
    assert "no time of day" in str(_put(b, 422, group_by="dueDate", group_every="hour"))


def test_periods_of_an_hour():
    assert splits.period("2026-04-01T23:59:59", "hour") == "2026-04-01 23:00" and splits.period("2026-04-01", "hour") == "2026-04-01 00:00"
    assert splits.between(["2026-04-01 23:00", "2026-04-02 01:00"], "hour") == ["2026-04-01 23:00", "2026-04-02 00:00", "2026-04-02 01:00"]


@pytest.mark.parametrize("n, width, name", [("-0.01", 50, "-50 to under 0"), ("0", 50, "0 to under 50"), ("50", 50, "50 to under 100"),
                                            ("1234.5", 1000, "1,000 to under 2,000"), ("0.3", 0.1, "0.3 to under 0.4")])
def test_where_a_step_begins(n, width, name):
    assert splits.step(Decimal(n), width) == name and splits.steps([name], width) == [name]


def test_steps_are_in_order_and_an_empty_one_is_there(b):
    _put(b, aggregate="count", property=None, group_by="amount", group_width=50)
    assert _groups(b) == [("-50 to under 0", 1), ("0 to under 50", 1), ("50 to under 100", 1), ("100 to under 150", 2)]
    assert b.get("measures/due")["group_width"] == 50
    for wrong in ({"group_width": 0}, {"group_width": 5, "group_bands": [1]}, {"group_width": 5, "group_every": "day"}, {"group_by": None, "group_width": 5}):
        _put(b, 422, **{"group_by": "amount", **wrong})
    assert "not a number" in str(_put(b, 422, group_by="status", group_width=5))


def test_far_apart_steps_leave_out_the_empty_ones():
    assert len(splits.steps(["0 to under 1", "1,000,000 to under 1,000,001"], 1)) == 2


def test_billed_per_region_of_the_customer(b):
    _formula(b, b.inv, "region", "value_of(Customer, region)")
    _put(b, name="billed", title="Billed", aggregate="sum", property="amount", group_by="region")
    assert dict(_groups(b, "billed")) == {"West": 150, "South": 30, "west": -7, None: 120.5}


@pytest.mark.parametrize("text, want", [
    ("value_of(Invoice, status)", {"c1": None, "c2": "open", "c3": "open"}),
    ("value_of(Invoice, dueDate, status = 'paid')", {"c1": "2026-04-04", "c2": None, "c3": None}),
    ("different(Invoice, status)", {"c1": 2, "c2": 1, "c3": 1}), ("different(Invoice, amount, amount > 1000)", {"c1": 0, "c2": 0, "c3": 0}),
    ("values_of(Invoice, status)", {"c1": "open; paid", "c2": "open", "c3": "open"}),
    ("values_of(Invoice, amount)", {"c1": "50; 100", "c2": "30", "c3": "-7"}),
    ("values_of(Invoice, dueDate)", {"c1": "2026-04-01; 2026-04-04", "c2": "2026-04-30", "c3": "2026-05-01"})])
def test_values_of_linked_records(b, text, want):
    _formula(b, b.cust, "found", text)
    got = {}
    for o in b.get(f"objects?type_id={b.cust['id']}")["items"]:
        if o["key"] in want:
            got[o["key"]] = next(c["value"] for c in b.get(f"objects/{o['id']}")["calculated"] if c["name"] == "found")
    assert got == want


def test_a_long_text_of_values_says_how_many_more():
    from dragdata.datagram.linked import _different
    assert _different([f"v{i:02}" for i in range(25)], True).endswith("v19; and 5 more") and _different(["Pune", "PUNE", "Surat"], False) == 2


def test_an_older_datagram_reads_metrics_without_steps():
    d = M.MeasureDefinition(kind="metric", name="ab", title="All of them", object_type_id="x")
    assert "group_width" not in M.stored(d)


def test_a_workspace_function_from_before_with_the_same_name_is_not_taken_over(b, monkeypatch):
    code = 'def different(a: number, b: number) -> yesno:\n    """Whether two numbers differ."""\n    return a != b\n'
    body = {"code": code, "examples": [{"given": [1, 2], "gives": True}], "replaces": 0}
    assert "different" in str(b.call("PUT", "functions", body, 409))
    with monkeypatch.context() as before:
        before.delitem(L.FUNCTIONS, "different")
        b.call("PUT", "functions", body)
    assert "Give that function another name" in str(_formula(b, b.cust, "found", "different(Invoice, status)", 422))


def test_steps_of_long_numbers_keep_every_digit():
    long = 10**34 + 1
    names = [splits.step(Decimal(n), 1) for n in (long, long + 2)]
    assert names[0] == f"{long:,} to under {long + 1:,}" and len(splits.steps(names, 1)) == 3


def test_a_step_that_is_too_narrow_to_be_told_apart_is_refused(b):
    assert "too narrow" in str(_put(b, 422, aggregate="count", property=None, group_by="amount", group_width=1e-100))
    assert splits.step(Decimal(10**29), splits.NARROWEST).count(" to under ") == 1
    a, z = splits.step(Decimal(10**29), splits.NARROWEST).split(" to under ")
    assert a != z


def test_a_middle_in_the_last_second_of_all():
    d = M.MeasureDefinition(kind="metric", name="ab", title="All of them", object_type_id="x", aggregate="avg", property="p")
    last = Decimal((datetime.max - datetime.min) // timedelta(microseconds=1))
    assert M._as_date(d, [last, last], "datetime") == "9999-12-31T23:59:59" and M._as_date(d, [last - 10**7], "datetime") == "9999-12-31T23:59:50"


def test_only_single_values_are_told_apart(b):
    code = 'def pair(x: number) -> list[number]:\n    """The number, twice."""\n    return [x, x]\n'
    b.call("PUT", "functions", {"code": code, "examples": [{"given": [1], "gives": [1, 1]}], "replaces": 0})
    for how in ("different", "values_of"):
        assert "one value of each record" in str(_formula(b, b.cust, "found", f"{how}(Invoice, pair(amount))", 422))


def test_a_long_number_in_a_text_keeps_its_digits():
    assert F.say(Decimal("1234567890123456789012345678901234.50")) == "1234567890123456789012345678901234.5" and F.say(Decimal("100")) == "100"
