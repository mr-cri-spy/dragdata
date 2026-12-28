"""Medians, percentiles, and metrics split into bands of a number."""
from __future__ import annotations

from decimal import Decimal

import pytest

from dragdata.datagram import measures as M
from dragdata.datagram import splits

from .test_actions import Client

ROWS = """invoice_id,customer_id,amount,status,days_late
I1,C1,100,open,-3
I2,C1,50,paid,0
I3,C2,30,open,29.5
I4,C2,7,open,30
I5,C2,5000,paid,95
I6,C3,13,open,
"""


@pytest.fixture
def b(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", ROWS.encode())])
    c.inv = next(t for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    assert next(p["type"] for p in c.inv["properties"] if p["name"] == "daysLate") == "decimal"
    return c


def _put(b, status=200, **over):
    return b.call("PUT", "measures", {"kind": "metric", "name": "aged", "title": "Aged amount", "object_type_id": b.inv["id"],
                                      "aggregate": "sum", "property": "amount", **over}, status)


def _result(b):
    return b.get("measures/aged")["result"]


@pytest.mark.parametrize("values, place, is_", [([5], 90, "5"), ([1, 2], 50, "1.5"), ([3, 1, 2], 50, "2"), ([1, 2, 3, 4, 5], 90, "4.6"),
                                                ([10, 20, 30, 40], 25, "17.5"), ([1, 2, 3], 99, "2.98")])
def test_a_percentile_is_as_in_a_spreadsheet(values, place, is_):
    assert M._percentile([Decimal(v) for v in values], place) == Decimal(is_)


@pytest.mark.parametrize("n, name", [("-0.01", "under 0"), ("0", "0 to under 2.5"), ("2.5", "2.5 to under 1,000"), ("1000", "1,000 or more")])
def test_where_a_number_falls(n, name):
    assert splits.band(Decimal(n), [0, 2.5, 1000]) == name in splits.bands([0, 2.5, 1000])


def test_the_median_is_not_moved_by_one_large_value(b):
    _put(b, aggregate="percentile", percentile=50)
    assert _result(b)["value"] == 40, "between 30 and 50"
    _put(b, aggregate="percentile", percentile=50, group_by="status")
    assert {g["group"]: g["value"] for g in _result(b)["groups"]} == {"open": 21.5, "paid": 2525}
    _put(b, aggregate="percentile", percentile=50, conditions=[{"property": "status", "op": "eq", "value": "gone"}])
    assert _result(b)["value"] is None


def test_bands_are_in_order_and_an_empty_one_is_there(b):
    _put(b, group_by="daysLate", group_bands=[0, 30, 60, 90])
    want = [("under 0", 100), ("0 to under 30", 80), ("30 to under 60", 7), ("60 to under 90", 0), ("90 or more", 5000), (None, 13)]
    assert [(g["group"], g["value"]) for g in _result(b)["groups"]] == want
    _put(b, group_by="daysLate", group_bands=[0, 30, 60, 90], aggregate="avg", then_by="status")
    r = _result(b)
    assert [g["value"] for g in r["groups"]] == [100, 40, 7, None, 5000, 13] and r["groups_hidden"] == 0
    assert r["cells"][1] == [{"paid": 50, "open": 30}[c["group"]] for c in r["columns"]] and r["cells"][3] == [None, None]


def test_two_bands_must_differ_as_they_are_compared(b):
    ends = [1e23, 99999999999999991611393]  # the first is a little less than it says, so these are in order only as they are kept
    assert ends[0] < ends[1] and Decimal(str(ends[0])) > ends[1]
    _put(b, 422, group_by="daysLate", group_bands=ends)
    _put(b, group_by="daysLate", group_bands=[0.1, 0.2])


def test_parts_of_a_metric_are_split_into_the_same_bands(b):
    _put(b, name="paid_only", title="Paid amounts", conditions=[{"property": "status", "op": "eq", "value": "paid"}])
    _put(b, group_by="daysLate", group_bands=[30], over="paid_only")
    assert [(g["group"], g["value"]) for g in _result(b)["groups"]] == [("under 30", 3.6), ("30 or more", 1.0014), (None, None)]


def test_a_formula_can_be_split_into_bands(b):
    b.call("PUT", f"ontology/types/{b.inv['id']}/formulas", {"name": "weeksLate", "formula": "daysLate / 7"})
    _put(b, group_by="weeksLate", group_bands=[1, 10], aggregate="count", property=None)
    assert [(g["group"], g["value"]) for g in _result(b)["groups"]] == [("under 1", 2), ("1 to under 10", 2), ("10 or more", 1), (None, 1)]


def test_what_makes_no_sense_is_refused(b):
    for wrong in ({"aggregate": "percentile"}, {"percentile": 50}, {"aggregate": "percentile", "percentile": 100}, {"group_bands": [1]},
                  {"group_by": "daysLate", "group_bands": [3, 3]}, {"group_by": "daysLate", "group_bands": list(range(13))},
                  {"group_by": "daysLate", "group_bands": [1], "group_every": "month"}):
        _put(b, 422, **wrong)
    assert "not a number" in str(_put(b, 422, group_by="status", group_bands=[1]))


def test_an_older_datagram_reads_metrics_that_use_neither():
    d = M.MeasureDefinition(kind="metric", name="ab", title="All of them", object_type_id="x")
    assert not {"percentile", "group_bands"} & M.stored(d).keys()
