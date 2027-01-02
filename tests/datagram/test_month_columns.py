"""Sheets with a column for each month are read as a list with a row for each month. All names and numbers are made up."""
from __future__ import annotations

import datetime as dt

import pytest

from dragdata.datagram.extract.tabular import extract_csv

from .test_asked_numbers import Asker, table
from .test_office_exports import sheet

WIDE = [("Asha Stores", 10000, 12000, 9000, 31000), ("Balaji Traders", 5000, 0, 7000, 12000), ("Chetan Electricals", "", 400, "", 400)]
HEAD = "Customer,Apr-26,May-26,Jun-26,Total"
CITIES = table("Customers.csv", "Customer,City", [("Asha Stores", "Pune"), ("Balaji Traders", "Surat"), ("Chetan Electricals", "Pune")])


def read(head, *rows, name="Sales.csv", max_rows=100):
    return extract_csv("\n".join([head, *rows]).encode(), name, max_rows).tables[0]


def test_each_month_is_a_row_and_empty_is_not_zero():
    name, data = table("Sales.csv", HEAD, WIDE)
    t = extract_csv(data, name, 100).tables[0]
    assert t.columns == ["Customer", "Month", "Value"] and len(t.rows) == 7
    assert t.rows[-1] == {"Customer": "Chetan Electricals", "Month": "2026-05-01", "Value": "400"} and t.locations[-1] == {"line": 4, "column": "May-26"}
    assert {"Customer": "Balaji Traders", "Month": "2026-05-01", "Value": "0"} in t.rows
    assert any("each of 3 months" in n and "Total was left out" in n for n in t.notes)


@pytest.mark.parametrize("head, name, months", [
    ("Item,April 2026,May 2026,June 2026", "Sales.csv", ["2026-04-01", "2026-05-01", "2026-06-01"]),
    ("Item,2026-04,2026-05,2026-06", "Sales.csv", ["2026-04-01", "2026-05-01", "2026-06-01"]),
    ("Item,Apr,Dec,Jan", "Sales 2026-27.csv", ["2026-04-01", "2026-12-01", "2027-01-01"]),
    ("Item,Apr,Dec,Jan", "Sales FY 2026-2027.csv", ["2026-04-01", "2026-12-01", "2027-01-01"]),
    ("Item,Apr,Dec,Jan", "Sales.csv", None), ("Item,Apr,Dec,Jan", "Sales 2025-26 and 2026-27.csv", None),
    ("Item,Apr-26,May-26,Rate", "Sales.csv", None), ("Item,March Street,May Street,April Street", "Shops.csv", None)])
def test_how_months_are_written(head, name, months):
    t = read(head, "Wire,1,2,3", "Bulb,4,5,6", name=name)
    assert [r.get("Month") for r in t.rows[:3]] == (months or [None, None]) and ("Month" in t.columns) == bool(months)


@pytest.mark.parametrize("head", ["Item,2026-04-15,2026-05-15,2026-06-15", 'Item,"April 15, 2026","May 15, 2026","June 15, 2026"', "Item,Apr-26-2026,May-26-2026,Jun-26-2026"])
def test_a_day_is_no_month(head):
    t = read(head, "Wire,1,2,3", "Bulb,4,5,6")
    assert "Month" not in t.columns and len(t.rows) == 2


@pytest.mark.parametrize("head, rows", [
    ("Customer,Opening Balance,Apr-26,May-26,Jun-26", [*(f"C{i},50,1,2,3" for i in range(20)), "Asha,pending,1,2,3"]),
    ("Customer,Opening Balance,Apr-26,May-26,Jun-26", [f"C{i},{50 if i < 1000 else 'pending'},1,2,3" for i in range(2001)]),
    ("Shop,Mobile Revenue,Apr-26,May-26,Jun-26", ["Asha,50,1,2,3", "Bala,60,4,5,6"]),
    ("Shop,Mobile,Apr-26,May-26,Jun-26", ["Asha,50,1,2,3", "Bala,60,4,5,6"]),
    ("Item,Apr-26,May-26,Jun-26", ["Wire,10%,0.2,0.3", "Bulb,20%,0.1,0.4"]),
    ("Item,Apr-26,May-26,Jun-26", ["Wire,,,", "Bulb,,,"])])
def test_what_would_count_twice_or_lose_its_number_stays_as_it_is(head, rows):
    t = read(head, *rows, max_rows=10_000)
    assert t.columns == head.split(",") and len(t.rows) == len(rows)


def test_phone_numbers_can_stand_beside_each_month():
    assert read("Shop,Mobile,Apr-26,May-26,Jun-26", "Asha,9876543210,1,2,3", "Bala,9876543211,4,5,6").columns == ["Shop", "Mobile", "Month", "Value"]


def test_a_row_without_any_number_is_no_record_and_the_notes_say_so():
    t = read("Customer,Apr-26,May-26,Jun-26", "Asha,1,2,3", "Bala,,,")
    assert [r["Customer"] for r in t.rows] == ["Asha"] * 3 and any("1 row(s) hold no number" in n for n in t.notes)


@pytest.mark.parametrize("head, rows", [
    ("Name,Apr-26,May-26,Jun-26", ["Ravi,P,A,P", "Sana,P,P,P"]),
    ("Customer,Opening Balance,Apr-26,May-26,Jun-26", ["Asha,50,1,2,3", "Bala,60,4,5,6"]),
    ("Customer,Apr-26,May-26,Jun-26,Total", ["Asha,1,2,3,7", "Bala,4,5,6,15"]),
    ("Customer,Month,Apr-26,May-26,Jun-26", ["Asha,x,1,2,3", "Bala,y,4,5,6"]),
    ("Customer,Apr-26 Qty,May-26 Qty,Jun-26 Value", ["Asha,1,2,3", "Bala,4,5,6"])])
def test_what_could_be_read_wrongly_stays_as_it_is(head, rows):
    t = read(head, *rows)
    assert t.columns == head.split(",") and len(t.rows) == 2


def test_codes_stay_beside_each_month_and_too_many_rows_are_not_made():
    head, rows = "Sr No,Item Code,HSN,Apr-26,May-26,Jun-26", ["1,I1,8544,1,2,3", "2,I2,8539,4,5,6"]
    assert read(head, *rows).columns == ["Sr No", "Item Code", "HSN", "Month", "Value"]
    t = read(head, *rows, max_rows=5)
    assert t.columns == head.split(",") and any("too many rows" in n for n in t.notes)


def test_in_excel():
    days = [dt.datetime(2026, m, 1) for m in (4, 5, 6)]
    t = sheet(["Quantity sold"], ["Item", *days], ["Wire", 1, 2, 3], ["Bulb", 4, 5, 6])
    assert t.columns == ["Item", "Month", "Quantity"] and t.rows[1] == {"Item": "Wire", "Month": "2026-05-01", "Quantity": 2}
    t = sheet(["Item", "Apr-26", None, "May-26", None, "Jun-26", None, "Total", None], [None, *["Qty", "Value"] * 4],
              ["Wire", 1, 10, 2, 20, 3, 30, 6, 60], ["Bulb", 4, 40, 5, 50, 6, 60, 15, 150])
    assert t.columns == ["Item", "Month", "Qty", "Value"] and t.rows[-1] == {"Item": "Bulb", "Month": "2026-06-01", "Qty": 6, "Value": 60}
    assert t.locations[-1]["column"] == "Jun-26 Qty, Jun-26 Value"


@pytest.mark.parametrize("name, kind", [("Sales by customer.csv", "Sale"), ("Customers 2026-27.csv", "CustomerMonth"), ("Sales 2026-27.csv", "Sale")])
@pytest.mark.parametrize("first", [True, False])
def test_a_month_of_a_customer_is_no_customer(dg, name, kind, first):
    ws = dg.workspace()
    for f in [CITIES, table(name, HEAD, WIDE)][::1 if first else -1]:
        dg.upload(ws, [f])
    a = Asker(dg, ws)
    types = {t["name"]: t for t in a.c.get(f"/api/dg/workspaces/{ws}/ontology").json()["object_types"]}
    assert {n: t["object_count"] for n, t in types.items()} == {"Customer": 3, kind: 7} and types[kind]["key_property"] is None
    if kind == "Sale":
        assert a.value("total sales") == 43400 and a.value("total sales in May 2026") == 12400
        assert a.groups("total sales by month") == [("2026-04", 15000), ("2026-05", 12400), ("2026-06", 16000)]
        assert a.groups("total sales by customer")[0] == ("Asha Stores", 31000)


@pytest.mark.parametrize("head", ["Customer ID", "Customer Name", "ID", "Name"])
def test_the_months_of_customers_add_no_customers(dg, head):
    ws = dg.workspace()
    dg.upload(ws, [("people.csv", b"Customer ID,City\nC1,Pune\nC2,Surat\n"), table("Customers.csv", f"{head},Apr-26,May-26,Jun-26", [("C1", 1, 2, 3), ("C2", 4, 5, 6)])])
    a = Asker(dg, ws)
    types = {t["name"]: t["object_count"] for t in a.c.get(f"/api/dg/workspaces/{ws}/ontology").json()["object_types"]}
    assert types == {"Customer": 2, "CustomerMonth": 6}
    if head == "Customer ID":
        assert dict(a.groups("total value by the customer's city")) == {"Pune": 6, "Surat": 15}


def test_the_id_leads_to_the_customer_also_if_this_file_comes_first(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Customers.csv", "Customer ID,Apr-26,May-26,Jun-26", [("C1", 1, 2, 3), ("C2", 4, 5, 6)])])
    types = {t["name"]: t["object_count"] for t in dg.client.get(f"/api/dg/workspaces/{ws}/ontology").json()["object_types"]}
    assert types == {"Customer": 2, "CustomerMonth": 6}
