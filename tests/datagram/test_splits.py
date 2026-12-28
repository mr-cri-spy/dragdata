"""Metrics per day, week, month, quarter or year, and split by two properties."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from dragdata.datagram import measures as M
from dragdata.datagram import splits

from .test_actions import Client

ROWS = """invoice_id,customer_id,amount,status,billed
I1,C1,100,open,2026-01-31
I2,C1,50,paid,2026-01-05
I3,C2,30,open,2026-03-31
I4,C2,7,open,2026-04-01
I5,C2,5,paid,
"""


@pytest.fixture
def b(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", ROWS.encode())])
    c.inv = next(t for t in c.get("ontology")["object_types"] if t["name"] == "Invoice")
    assert next(p["type"] for p in c.inv["properties"] if p["name"] == "billed") == "date"
    return c


def _put(b, status=200, **over):
    return b.call("PUT", "measures", {"kind": "metric", "name": "billed", "title": "Billed amount", "object_type_id": b.inv["id"],
                                      "aggregate": "sum", "property": "amount", "group_by": "billed", **over}, status)


def _groups(b, name="billed"):
    return [(g["group"], g["value"]) for g in b.get(f"measures/{name}")["result"]["groups"]]


@pytest.mark.parametrize("day, every, starts, name", [
    ("2026-04-03", "day", 1, "2026-04-03"), ("2026-04-03T23:30:00+05:30", "day", 1, "2026-04-03"), ("2027-01-02", "week", 1, "2026-W53"),
    ("2026-04-03", "month", 1, "2026-04"), ("2026-04-03", "quarter", 1, "2026 Q2"), ("2026-04-01", "quarter", 4, "2026-27 Q1"),
    ("2026-03-31", "quarter", 4, "2025-26 Q4"), ("2026-03-31", "year", 4, "2025-26"), ("2099-12-31", "year", 4, "2099-00"),
    ("2026-01-01", "year", 1, "2026"), ("soon", "month", 1, None), ("0001-01-01", "year", 4, None), ("9999-12-31", "week", 1, None)])
def test_names(day, every, starts, name):
    assert splits.period(day, every, starts) == name


@pytest.mark.parametrize("every", ["day", "week", "month", "quarter", "year"])
@pytest.mark.parametrize("starts", [1, 4, 12])
def test_periods_in_between_are_all_there_and_in_order(every, starts):
    days = [date(2025, 11, 3) + timedelta(days=i) for i in range(390)]
    names = list(dict.fromkeys(splits.period(d, every, starts) for d in days))
    assert names == sorted(names) == splits.between({names[-1], names[0]}, every, starts)


def test_a_date_that_is_a_mistake_does_not_fill_the_page():
    assert splits.between({"2026-01", "2926-01"}, "month") == ["2026-01", "2926-01"] and splits.between([], "day") == []


def test_per_month_in_order_with_the_empty_ones(b):
    _put(b, group_every="month")
    assert _groups(b) == [("2026-01", 150), ("2026-02", 0), ("2026-03", 30), ("2026-04", 7), (None, 5)]
    _put(b, group_every="month", aggregate="avg")
    assert _groups(b)[:2] == [("2026-01", 75), ("2026-02", None)], "an average of nothing is not zero"
    _put(b, group_every="quarter", year_starts=4)
    assert _groups(b) == [("2025-26 Q4", 180), ("2026-27 Q1", 7), (None, 5)]
    _put(b)
    assert ("2026-01-31", 100) in _groups(b), "as before, each date by itself"


def test_the_latest_periods_are_shown(b, monkeypatch):
    monkeypatch.setattr(M, "MAX_GROUPS", 2)
    _put(b, group_every="month")
    r = b.get("measures/billed")["result"]
    assert [g["group"] for g in r["groups"]] == ["2026-03", "2026-04", None] and r["groups_hidden"] == 2


def test_split_by_two(b, monkeypatch):
    _put(b, group_every="month", then_by="status")
    r = b.get("measures/billed")["result"]
    assert [(c["group"], c["value"]) for c in r["columns"]] == [("open", 137), ("paid", 55)] and r["columns_hidden"] == 0
    assert r["cells"] == [[100, 50], [0, 0], [30, 0], [7, 0], [0, 5]]
    assert [g["value"] for g in r["groups"]] == [sum(row) for row in r["cells"]]
    monkeypatch.setattr(M, "MAX_COLUMNS", 1)
    r = b.get("measures/billed")["result"]
    assert r["columns_hidden"] == 1 and r["cells"][0] == [100]


def test_metrics_worked_out_from_others_are_split_alike(b):
    _put(b, name="paid_part", title="Paid part", group_by=None, conditions=[{"property": "status", "op": "eq", "value": "paid"}])
    _put(b, name="net", title="Net of paid", group_every="month", then_by="status", minus=["paid_part"])
    r = b.get("measures/net")["result"]
    assert _groups(b, "net") == [("2026-01", 100), ("2026-02", 0), ("2026-03", 30), ("2026-04", 7), (None, 0)]
    assert r["cells"][0] == [100, 0] and r["cells"][1] == [0, 0]
    _put(b, name="share", title="Share paid", group_every="month", then_by="status", over="paid_part", percent=True)
    r = b.get("measures/share")["result"]
    assert _groups(b, "share")[:2] == [("2026-01", 3), ("2026-02", None)], "nothing is divided by zero"
    at = [c["group"] for c in r["columns"]].index("paid")
    assert r["cells"][0][at] == 1 and r["cells"][2][at] is None


def test_what_cannot_be_split(b):
    for over in ({"group_every": "month", "group_by": "status"}, {"group_every": "month", "group_by": None}, {"then_by": "billed"},
                 {"then_by": "status", "group_by": None}, {"year_starts": 4}, {"group_every": "month", "year_starts": 4},
                 {"group_every": "year", "year_starts": 13}, {"then_by": "ghost"}, {"group_every": "decade"}):
        _put(b, 422, **over)


def test_a_second_split_that_is_hidden_hides_the_metric_and_follows_a_rename(b):
    _put(b, group_every="month", then_by="status")
    ed = b.member("ed@example.test", "editor")
    b.call("POST", f"ontology/types/{b.inv['id']}/rename-property", {"property": "status", "to": "state"})
    m = b.get("measures/billed")
    assert m["then_by"] == "state" and m["result"]["cells"][0] == [100, 50]
    b.call("PUT", f"ontology/types/{b.inv['id']}/visibility", {"property": "state", "visible_to": "owner"})
    assert b.get("measures/billed", ed)["result"] is None


def test_an_older_datagram_can_read_a_metric_without_them(b):
    _put(b)
    with b.dg.rt.engine.connect() as conn:
        d = M._saved(conn, b.ws, "billed")[0]
    assert not {"group_every", "year_starts", "then_by"} & M.stored(d).keys()


def test_asking_tells_the_latest_periods_but_none_to_come(b):
    _put(b, group_every="year")
    this = date.today().year
    far = "".join(f"J{i},C1,1,open,{this + 3 + i}-01-01\n" for i in range(M.MAX_GROUPS + 5))  # more than are shown
    b.dg.upload(b.ws, [("next.csv", f"invoice_id,customer_id,amount,status,billed\nI8,C1,3,open,{this}-01-01\n{far}".encode())])
    said = b.call("POST", "ask", {"question": "billed amount"})["answer"]
    assert " By year: " in said and f" {this}: " in said and str(this + 3) not in said


def test_every_cell_is_given_without_the_empty_ones(b):
    _put(b, group_by="status", then_by="billed")
    with b.dg.rt.engine.connect() as conn:
        r = M.list_measures(conn, b.ws, M.EVERYTHING, "billed", every_group=True)[0]["result"]
    assert "cells" not in r and len(r["filled"]) == 5 < len(r["groups"]) * len(r["columns"])
    assert ["open", "2026-01-31", 100] in r["filled"] and ["paid", None, 5] in r["filled"]


def test_an_idea_per_month(b):
    titles = {s["definition"]["title"]: s for s in b.get("measures/suggestions")["items"]}
    idea = titles["Amount of invoices per month"]
    assert idea["definition"]["group_every"] == "month" and idea["result"]["groups"][0]["group"] == "2026-01"
    b.call("PUT", "measures", idea["definition"])


def test_a_dashboard_shows_the_table(b):
    _put(b, group_every="month", then_by="status")
    did = b.call("POST", "dashboards", {"name": "Money", "tiles": [{"kind": "chart", "measure": "billed"}]})["id"]
    tile = b.get(f"dashboards/{did}?only=[]")["tiles"][0]
    assert tile["about"]["group_every"] == "month" and tile["result"]["cells"][0] == [100, 50]


def test_long_numbers_keep_every_digit():
    long = 10**34 + 1
    assert splits.bands([0, long]) == ["under 0", f"0 to under {long:,}", f"{long:,} or more"]
    assert M._percentile([Decimal(long), Decimal(long + 1)], 50) == Decimal(f"{long}.5")
