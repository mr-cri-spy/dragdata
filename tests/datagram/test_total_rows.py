"""Files as people export them: titles above the header, blank lines, and rows with totals."""
from __future__ import annotations

import io

import openpyxl
import pytest

from dragdata.datagram.extract import extract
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


def sheet(*rows, merge=None):
    wb = openpyxl.Workbook()
    for row in rows:
        wb.active.append(row)
    if merge:
        wb.active.merge_cells(merge)
    out = io.BytesIO()
    wb.save(out)
    return extract_xlsx(out.getvalue(), "x.xlsx", 100).tables[0]


def test_formulas_without_a_saved_result_are_named():
    t = sheet(["item", "qty", "amount"], ["A", 2, "=B2*5"], ["B", 3, "=B3*5"], ["Total", None, "=SUM(C2:C3)"])
    assert [r["item"] for r in t.rows] == ["A", "B"] and any(n.startswith("3 formula cell(s) have no saved result") for n in t.notes)


def test_words_in_a_merged_cell_stand_for_all_its_rows():
    rows = ["region", "city", "sales"], ["North", "Delhi", 5], [None, "Agra", 6], ["South", "Kochi", 7]
    assert [r["region"] for r in sheet(*rows, merge="A2:A3").rows] == ["North", "North", "South"]
    assert [r["region"] for r in sheet(*rows).rows] == ["North", None, "South"]  # not merged: nothing is guessed


def test_a_number_in_a_merged_cell_counts_once():
    t = sheet(["city", "sales"], ["Delhi", 5], ["Agra", None], merge="B2:B3")
    assert [r["sales"] for r in t.rows] == [5, None]


def test_years_can_be_column_names():
    t = sheet(["Sales by year"], ["region", 2024, 2025], ["North", 5, 6], ["South", 7, 8])
    assert t.columns == ["region", "2024", "2025"] and len(t.rows) == 2
    assert sheet(["Period", "Jan 2026"], ["item", "qty", "amount"], ["A", 1, 5], ["B", 1, 6]).columns == ["item", "qty", "amount"]
    assert read("Sales by year\nregion,2024,2025\nNorth,5,6\n")[0] == ["North"]


def test_a_total_of_marked_amounts_is_left_out():
    t = extract("csv", b'party,balance,share\nA,"1,200.00 Dr",60%\nB,200.00 Cr,40%\nTotal,"1,000.00 Dr",100%\n', "b.csv", max_rows=99).tables[0]
    assert [r["party"] for r in t.rows] == ["A", "B"] and "Line 4 holds totals" in t.notes[0]


def test_a_total_without_the_mark_of_the_rows_above_it():
    assert read('party,balance\nA,"1,200.00 Dr"\nB,200.00 Cr\nTotal,"1,000.00"\n')[2] == [
        "Line 4 holds totals and was left out, so that nothing is counted twice"]


def test_a_percentage_near_the_sum_is_not_a_total():
    assert len(read("item,share\nA,20%\nB,30%\n,49.5%\n")[0]) == 3
    assert len(read("item,share\nA,20%\nB,30%\n,50%\n")[0]) == 2


def test_a_total_in_a_word_or_markdown_table_is_left_out():
    docx = pytest.importorskip("docx")
    doc = docx.Document()
    table = doc.add_table(rows=0, cols=3)
    for row in (("Item", "City", "Amount"), ("Bolt", "Pune", "1,200"), ("", "", ""), ("Nut", "Delhi", "300"), ("Total", "", "1,500")):
        for cell, text in zip(table.add_row().cells, row):
            cell.text = text
    table.rows[4].cells[0].merge(table.rows[4].cells[1])  # as people draw it: "Total" across the first columns
    buf = io.BytesIO()
    doc.save(buf)
    t = extract("docx", buf.getvalue(), "bill.docx", max_rows=99).tables[0]
    assert [r["Item"] for r in t.rows] == ["Bolt", "Nut"] and [x["row"] for x in t.locations] == [2, 4]
    assert "Row 5 holds totals" in t.notes[0]
    md = extract("md", b"| Item | Amount |\n| --- | --- |\n| Bolt | 5 |\n| Nut | 7 |\n| Total | 12 |\n", "bill.md", max_rows=99).tables[0]
    assert [r["Item"] for r in md.rows] == ["Bolt", "Nut"]


def test_merged_cells_in_a_word_table():
    docx = pytest.importorskip("docx")
    doc = docx.Document()
    t = doc.add_table(rows=6, cols=4)
    for row, values in zip(t.rows, [["region", "item", "amount", "freight"], ["North", "Bolt", "100", "70"], ["", "Nut", "50", ""],
                                    ["South", "Bolt", "30", "20"], ["Closed branches", "", "", ""], ["Total", "", "180", "90"]]):
        for cell, value in zip(row.cells, values):
            cell.text = value
    t.cell(1, 0).merge(t.cell(2, 0))
    t.cell(1, 3).merge(t.cell(2, 3))
    t.cell(4, 0).merge(t.cell(4, 3))
    t.cell(5, 0).merge(t.cell(5, 1))
    buf = io.BytesIO()
    doc.save(buf)
    t = extract("docx", buf.getvalue(), "sales.docx", max_rows=99).tables[0]
    assert [list(r.values()) for r in t.rows] == [
        ["North", "Bolt", "100", "70"], ["North", "Nut", "50", None], ["South", "Bolt", "30", "20"],
        ["Closed branches", None, None, None]]
    assert t.locations[-1] == {"table": 1, "row": 5}
    assert t.notes[0].startswith("2 cell(s) merged") and "holds totals and was left out" in t.notes[1]


def test_a_word_cell_merged_over_very_many_rows():
    docx = pytest.importorskip("docx")
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = docx.Document()
    t = doc.add_table(rows=1202, cols=2)
    for i, tr in enumerate(t._tbl.tr_lst):
        first, second = tr.tc_lst
        docx.table._Cell(second, t).text = f"item {i}" if i else "item"
        if i:
            mark = OxmlElement("w:vMerge")
            if i == 1:
                mark.set(qn("w:val"), "restart")
            first.get_or_add_tcPr().append(mark)
        if i < 2:
            docx.table._Cell(first, t).text = "North" if i else "region"
    buf = io.BytesIO()
    doc.save(buf)
    rows = extract("docx", buf.getvalue(), "stock.docx", max_rows=5000).tables[0].rows
    assert len(rows) == 1201 and rows[-1] == {"region": "North", "item": "item 1201"}
