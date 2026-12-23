"""Files as people export them: titles above the header, blank lines, and rows with totals."""
from __future__ import annotations

import io

import openpyxl
import pytest

from dragdata.datagram.extract.tabular import extract_csv, extract_xlsx

from .test_written_values import invoice, quality, total, w  # noqa: F401


def read(text):
    t = extract_csv(text.encode(), "x.csv", 1000).tables[0]
    return [next(iter(r.values())) for r in t.rows], [x["line"] for x in t.locations], t.notes


def test_a_total_does_not_count_twice(w):  # noqa: F811
    w.load("invoices.csv", "Invoices raised\nPeriod,Jan 2026,,\n\ninvoice_id,customer_id,amount\nI1,C1,\"1,25,000\"\n\nI2,C2,500\n"
                           "Grand Total,,\"1,25,500\"\n")
    assert total(w) == 125500 and invoice(w)["key_property"] == "invoiceId"
    d = next(d for d in w.get("datasets")["items"])
    assert [r["location"]["line"] for r in w.get(f"datasets/{d['id']}/rows")["items"]] == [5, 7]
    notes = [q["message"] for q in d["quality"]]
    assert notes == ["2 line(s) above the header were treated as titles",
                     "Line 8 holds totals and was left out, so that nothing is counted twice"]


def test_subtotals_and_the_total_under_them():
    keys, lines, notes = read("item,qty,amt\nA,1,10\nB,2,20\nSub-total,3,30\nC,1,5\nSubtotal:,1,5\nTotal (INR),4,35\n")
    assert keys == ["A", "B", "C"] and lines == [2, 3, 5] and len(notes) == 3


def test_a_total_without_a_word():
    assert read("item,qty,amt\nA,1,10\nB,2,20\n,3,30\n")[0] == ["A", "B"]
    assert len(read("item,qty,amt\nA,1,10\nB,2,20\n,3,31\n")[0]) == 3  # only part of it adds up


def test_a_last_total_that_is_wrong_is_left_out_and_named():
    keys, _, notes = read("item,amt\nA,10\nB,20\nTotal,25\n")
    assert keys == ["A", "B"] and notes[0].endswith("not the sums of the rows above it, so check the file")


@pytest.mark.parametrize("text", [
    "name,value\nTotal,100\nPaid,60\nOpen,40\n",            # a list where Total is a value
    "customer,limit\nShell,20\nTotal,90\nBP,10\n",          # a company with that name
    "id,name,amt\n1,Shell,20\n2,Total,20\n",                # the same, with a number in front
    "item,amt,day\nA,10,2026-01-01\nTotal,10,2026-01-02\n",  # it says more than numbers
    "note,qty\n,1\n,2\n,3\n",                              # the first column is often empty, and 3 is 1 + 2 by chance
    "note,qty\nx,1\n,2\n,3\ny,9\n",
    "item,amt\nTotals and more,10\nB,10\n"])
def test_real_rows_stay(text):
    assert len(read(text)[0]) == text.count("\n") - 1 and read(text)[2] == []


def test_the_header_is_found_only_under_a_title():
    assert read("Stock\nitem,qty\nA,1\n")[0] == ["A"]
    assert read("name\nx\ny\n")[0] == ["x", "y"]
    assert read("name,note,\nx,y,z\np,q,r\n")[0] == ["x", "p"]  # a header without its last name
    assert read("a,b\n1,2\n3,4\n")[0] == ["1", "3"]
    assert len(read("item\nA,1\nB,2\n")[0]) == 2  # a header that is too short is still the header


def test_lines_are_those_of_the_file():
    assert read("item,note\n\nA,\"one\ntwo\"\n\nB,x\n")[1] == [3, 6]


def test_the_same_in_a_workbook():
    wb = openpyxl.Workbook()
    for row in (["Stock report"], [], ["item", "qty", "amount"], ["A", 1, 10.1], ["B", 2, 20.2], ["TOTAL", 3, 30.3]):
        wb.active.append(row)
    out = io.BytesIO()
    wb.save(out)
    t = extract_xlsx(out.getvalue(), "stock.xlsx", 100).tables[0]
    assert [r["item"] for r in t.rows] == ["A", "B"] and [x["row"] for x in t.locations] == [4, 5]
    assert t.notes[-1].startswith("Row 6 holds totals")
