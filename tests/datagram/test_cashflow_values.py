"""How CashFlow reads amounts and dates: from a file mapped by hand and from a scheduled pull."""
from decimal import Decimal

import pytest

from dragdata.datagram import cashflow_feed as F
from dragdata.datagram.cashflow import amount

H = {"x-datagram-client": "web"}


def _import(dg, ws, rows, kind="invoice", **more):
    key = {"invoice": "invoice_number", "payment": "payment_ref"}[kind]
    return dg.client.post(f"/api/dg/workspaces/{ws}/cashflow/records/import", headers=H, json={"records": [
        {"record_type": kind, "external_id": r[key], "source_file": r.pop("file", "a.csv"), "attributes": r}
        for r in map(dict, rows)], **more})


def _cases(dg, ws):
    items = dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/exceptions", headers=H).json()["items"]
    return {(x["kind"], x["reference"]): x for x in items}


def _invoice(n, value, due="2026-01-31", **more):
    return {"invoice_number": n, "customer": "Asha Traders", "invoice_amount": value, "due_date": due, **more}


@pytest.mark.parametrize("text, value", [
    ("5,000/-", "5000"), ("Rs. 1,25,000/-", "125000"), ("4.85E+5", "485000"), ("(500)", "-500"), ("500-", "-500"),
    ("1.234,56", None), ("1,2", None), ("5 Cr", None), ("soon", None)])
def test_an_amount_is_read_whole_or_not_at_all(text, value):
    assert amount(text) == (None if value is None else Decimal(value))


@pytest.mark.parametrize("field, texts, values", [
    ("invoice_amount", ["1,200.00 Dr", "300 Dr."], [1200, 300]),
    ("invoice_amount", ["1,200.00 Dr", "300 Cr"], [1200, -300]),  # a credit note
    ("invoice_amount", ["1,200.00", "3,000 Cr"], [1200, -3000]),
    ("payment_amount", ["5,000.00 Cr", "2,000 (Cr)"], [5000, 2000]),
    ("payment_amount", ["5,000.00 Cr", "700 Dr"], [5000, -700]),  # paid out
    ("payment_amount", ["5,000.00 Dr", None], [5000, None]),
    ("invoice_amount", ["5 Cr", "12.5 Cr"], [None, None])])  # may as well be crore
def test_dr_and_cr_say_which_side_an_amount_is_on(field, texts, values):
    assert F._amounts(field, texts) == values


def test_an_amount_that_cannot_be_read_is_refused_and_not_counted_as_zero(dg):
    ws = dg.workspace("CashFlow unreadable")
    rows = [_invoice("I-1", "1,200.00 Dr"), _invoice("I-2", "to be agreed"), _invoice("I-3", "900 Dr", due="next week"),
            _invoice("I-4", "-")]
    refused = _import(dg, ws, rows)
    assert refused.status_code == 422
    said = refused.json()["detail"]
    assert "3 rows" in said and "1 with unreadable invoice amount" in said and "I-2" in said and "agreed" not in said
    assert dg.client.get(f"/api/dg/workspaces/{ws}/cashflow/summary", headers=H).json()["records"] == 0

    done = _import(dg, ws, rows, skip_unreadable=True).json()
    assert (done["records_inserted"], done["records_skipped"]) == (1, 3)
    assert set(_cases(dg, ws)) == {("overdue_invoice", "I-1")} and _cases(dg, ws)[("overdue_invoice", "I-1")]["exposure"] == 1200
    assert _import(dg, ws, rows[1:2], skip_unreadable=True).status_code == 422  # nothing would be left


def test_the_dates_of_one_file_are_read_one_way(dg):
    ws = dg.workspace("CashFlow dates")
    # Only the invoice dates show that this file writes the month first. The due dates follow them.
    done = _import(dg, ws, [_invoice("I-1", 5000, due="02/03/2026", invoice_date="01/25/2026"),
                            _invoice("I-2", 5000, due="03/04/2026", invoice_date="02/01/2026")]).json()
    assert done["day_first_assumed"] is False
    due = {ref: c["evidence"][0]["fields"]["due_date"] for (_, ref), c in _cases(dg, ws).items()}
    assert due == {"I-1": "2026-02-03", "I-2": "2026-03-04"}
    other = _import(dg, ws, [_invoice("I-3", 5000, due="02/03/2026", file="b.csv")]).json()  # another file, day first
    assert other["day_first_assumed"] is True
    assert _cases(dg, ws)[("overdue_invoice", "I-3")]["evidence"][0]["fields"]["due_date"] == "2026-03-02"


def test_what_the_file_said_is_kept_and_a_second_import_changes_nothing():
    record = {"record_type": "invoice", "external_id": "I-1", "source_file": "a.csv",
              "attributes": _invoice("I-1", "Rs 1,200.00", due="31/01/2026", paid_amount=200, note="kept")}
    (read,), skipped, first, _ = F.read_records([record])
    a = read["attributes"]
    assert (a["invoice_amount"], a["due_date"], a["paid_amount"], a["note"]) == ("1200.00", "2026-01-31", 200, "kept")
    assert a["_as_written"] == {"invoice_amount": "Rs 1,200.00", "due_date": "31/01/2026"}
    assert not skipped and first is None
    assert F.read_records([read])[0] == [read]


def test_sheets_of_one_workbook_are_read_apart():
    def row(n, day, sheet):
        return {"record_type": "invoice", "external_id": n, "source_file": "a.xlsx",
                "attributes": _invoice(n, 1, due=day, _source_location={"sheet": sheet, "row": 2})}
    read, *_ = F.read_records([row("A", "12/25/2026", "US"), row("B", "03/04/2026", "US"), row("C", "03/04/2026", "India")])
    assert [r["attributes"]["due_date"] for r in read] == ["2026-12-25", "2026-03-04", "2026-04-03"]


def test_a_scheduled_pull_reads_the_same_way():
    feed = F.Feed(record_type="payment", mapping={"external_id": "ID", "payment_amount": "Amount", "payment_date": "Date"})
    rows = [{"ID": "P-1", "Amount": "5,000/-", "Date": "12/25/2026"}, {"ID": "P-2", "Amount": "700 Dr", "Date": "03/04/2026"},
            {"ID": "P-3", "Amount": "1.234,56", "Date": "03/04/2026"}]
    got, skipped = F.read_rows("s", "bank", feed, ["ID", "Amount", "Date"], rows, [{"row": i} for i in range(3)])
    assert [(r["attributes"]["payment_amount"], r["attributes"]["payment_date"]) for r in got] == [
        (5000.0, "2026-12-25"), (-700.0, "2026-03-04")]
    assert skipped == {"unreadable payment amount": 1}
