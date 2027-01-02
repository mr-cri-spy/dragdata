"""Numbers and dates as businesses write them: lakhs and crores, currencies, and the day or the month first."""
from __future__ import annotations

from decimal import Decimal

import pytest

from dragdata.datagram.profiling import day_month_order, infer_kind, marked_as, parse_date, parse_number, read_number

from .test_actions import Client

INDIAN = ("invoice_id,customer_id,amount,invoice_date\nI1,C1,\"1,25,000.50\",05/01/2026\nI2,C1,\"Rs. 45,000\",25/01/2026\n"
          "I3,C2,\"₹2,10,000\",07/02/2026\nI4,C2,\"(5,000)\",08/02/2026\n")


@pytest.fixture
def w(dg):
    c = Client(dg)
    c.load = lambda name, text: dg.upload(c.ws, [(name, text.encode())])
    return c


def invoice(w):
    return next(t for t in w.get("ontology")["object_types"] if t["name"] == "Invoice")


def kinds(w):
    return {p["name"]: p["type"] for p in invoice(w)["properties"]}


def total(w):
    w.call("PUT", "measures", {"kind": "metric", "name": "billed", "title": "Billed", "object_type_id": invoice(w)["id"],
                               "aggregate": "sum", "property": "amount", "conditions": []})
    return w.get("measures/billed")["result"]["value"]


def quality(w, name="invoices"):
    d = next(d for d in w.get("datasets")["items"] if d["name"] == name)
    return {q["code"]: q["message"] for q in d["quality"]}


def dates(w):
    return {o["key"].upper(): o["properties"]["invoiceDate"] for o in w.get("objects?size=200")["items"]
            if o["properties"].get("invoiceDate")}


@pytest.mark.parametrize("text,value", [
    ("1,25,000", "125000"), ("12,34,56,789.50", "123456789.50"), ("125,000", "125000"), ("Rs. 500", "500"), ("Rs500", "500"),
    ("INR 1,200", "1200"), ("500 USD", "500"), ("₹ -500", "-500"), ("(1,200)", "-1200"), ("500-", "-500"), ("+5", "5"),
    ("1,2,3", None), ("1,25,00", None), ("(5", None), ("-5-", None), ("(-5)", None), ("1.234,56", None), ("12%", None),
    ("1,200 Cr", None), ("rsa 5", None), ("", None)])
def test_numbers(text, value):
    assert parse_number(text) == (None if value is None else Decimal(value))


@pytest.mark.parametrize("text,day_first,month_first", [
    ("03/04/2026", "2026-04-03", "2026-03-04"), ("25/01/2026", "2026-01-25", "2026-01-25"),
    ("01/25/2026", "2026-01-25", "2026-01-25"), ("3/4/26", "2026-04-03", "2026-03-04"),
    ("03-04-2026", "2026-04-03", "2026-03-04"), ("01-Feb-26", "2026-02-01", "2026-02-01"),
    ("1 February 2026", "2026-02-01", "2026-02-01"), ("03/04/2026 10:30", "2026-04-03T10:30:00", "2026-03-04T10:30:00"),
    ("03/04/2026 5:30 PM", "2026-04-03T17:30:00", "2026-03-04T17:30:00"),
    ("2026-02-01 10:00:00+05:30", "2026-02-01T10:00:00+05:30", "2026-02-01T10:00:00+05:30"),
    ("12:30 to 14", None, None), ("PO-1234", None, None), ("32/01/2026", None, None)])
def test_dates(text, day_first, month_first):
    assert parse_date(text) == day_first and parse_date(text, True) == month_first


def test_one_value_settles_the_order_of_a_column():
    assert day_month_order(["01/02/2026", "25/02/2026"]) == "day"
    assert day_month_order(["01/02/2026", "02/25/2026", None]) == "month"
    assert day_month_order(["25/02/2026", "02/25/2026"]) == "both"
    assert day_month_order(["01/02/2026"]) == "unknown"
    assert day_month_order(["2026-02-01", "02/02/2026"]) is None


def test_a_code_with_zeros_in_front_stays_a_code():
    assert infer_kind(["007", "012", "100"]) == "text" and infer_kind(["0", "10", "0.5"]) == "decimal"


def test_indian_amounts_add_up(w):
    w.load("invoices.csv", INDIAN)
    assert kinds(w)["amount"] == "decimal" and total(w) == 375000.5
    assert dates(w)["I1"] == "2026-01-05" and quality(w) == {}


def test_american_dates_are_not_read_two_ways(w):
    w.load("invoices.csv", "invoice_id,amount,invoice_date\nI1,5,01/02/2026\nI2,5,01/25/2026\n")
    assert dates(w) == {"I1": "2026-01-02", "I2": "2026-01-25"} and quality(w) == {}


def test_the_owner_is_told_when_the_order_is_not_clear(w):
    w.load("invoices.csv", "invoice_id,amount,invoice_date\nI1,5,01/02/2026\nI2,5,03/02/2026\n")
    assert dates(w)["I1"] == "2026-02-01" and list(quality(w)) == ["DATE_ORDER_ASSUMED"]
    w.load("invoices.csv", "invoice_id,amount,invoice_date\nI1,5,01/25/2026\nI2,5,25/01/2026\n")
    assert set(dates(w).values()) == {"2026-01-25"} and list(quality(w)) == ["MIXED_DATE_ORDER"]


def test_a_value_that_is_not_a_number_is_left_out_and_named(w):
    w.load("invoices.csv", "invoice_id,amount\n" + "".join(f"I{i},10\n" for i in range(1, 40)) + "I40,ask Ravi\n")
    assert total(w) == 390 and "1 value(s) are not numbers" in quality(w)["NOT_A_NUMBER"]
    assert "row 40" in quality(w)["NOT_A_NUMBER"] and "Ravi" not in quality(w)["NOT_A_NUMBER"]


def test_a_property_read_as_text_before_becomes_a_number(w):
    w.load("invoices.csv", "invoice_id,amount\nI1,to follow\nI2,not known\n")
    assert kinds(w)["amount"] == "text"
    w.load("invoices_feb.csv", "invoice_id,amount\nI8,500\nI9,700\n")
    assert kinds(w)["amount"] == "text"  # the first file is still there
    w.load("invoices.csv", INDIAN)
    assert kinds(w)["amount"] == "decimal" and total(w) == 376200.5


@pytest.mark.parametrize("texts,mark,values", [
    (["18%", "5 %", None, "12.5%"], "percent", ["0.18", "0.05", None, "0.125"]),
    (["18%", "0"], "percent", ["0.18", "0"]),
    (["18%", "18"], None, None), (["18%", "none yet"], None, None), (["18%", "5 Dr"], None, None),
    (["1,200.00 Dr", "300 Cr", "0.00", "Rs. 50/- (Dr)"], "dr_cr", ["1200.00", "-300", "0.00", "50"]),
    (["1,200.00 Dr", "300"], None, None), (["5 Cr", "12 Cr"], None, None), (["500", "600"], None, None)])
def test_a_mark_is_read_when_the_whole_column_settles_it(texts, mark, values):
    assert marked_as(texts) == mark
    if values:
        assert [read_number(t, mark) for t in texts] == [None if v is None else Decimal(v) for v in values]
        assert infer_kind(texts, mark) == "decimal"


@pytest.mark.parametrize("text", ["(20) Cr", "-30 Dr", "(30) Dr", "+20 Cr"])
def test_a_sign_next_to_dr_or_cr_is_not_guessed(text):
    assert read_number(text, "dr_cr") is None


def test_percentages_and_balances_can_be_calculated_with(w):
    w.load("invoices.csv", "invoice_id,amount,gst\nI1,\"1,200.00 Dr\",18%\nI2,\"3,000.00 Cr\",5%\nI3,\"2,00,000.00 Dr\",18%\n")
    assert kinds(w)["amount"] == kinds(w)["gst"] == "decimal"
    assert total(w) == 198200
    got = {o["key"].upper(): o["properties"]["gst"] for o in w.get("objects?size=200")["items"] if "gst" in o["properties"]}
    assert got == {"I1": 0.18, "I2": 0.05, "I3": 0.18}
    assert {"PERCENT", "DR_AND_CR"} <= set(quality(w)) and "NOT_A_NUMBER" not in quality(w)


def test_a_row_without_a_key_stays_the_same_object_however_its_column_is_read(w):
    w.load("slabs_jan.csv", "goods,city,gst\nBolt,Pune,18%\nNut,Pune,5%\nBolt,Delhi,18%\n")
    w.load("slabs_feb.csv", "goods,city,gst\nBolt,Pune,18%\nNut,Delhi,12\nNut,Pune,5%\n")  # not settled here: 12 or 12%?
    slabs = next(t for t in w.get("ontology")["object_types"] if "goods" in {p["name"] for p in t["properties"]})
    assert slabs["object_count"] == 4


@pytest.mark.parametrize("text, value", [("3 lakh", 300_000), ("1.5 Lakhs", 150_000), ("Rs. 2 crore", 20_000_000), ("2lac", 200_000), ("$3 lakh", 300_000), ("USD 3 lakh", 300_000), ("Rs. 3lakh", 300_000), ("₹1,50 lakh", None), ("-1 lakh", -100_000),
                                         ("5 Cr", None), ("lakh", None), ("1 lakh 20", None), ("3 lakh people", None), ("(3) lakh", None)])
def test_lakh_and_crore_in_words(text, value):
    assert parse_number(text) == value
