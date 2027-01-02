"""Files in the shape that office programs and banks give them. All names and numbers are made up."""
from __future__ import annotations

import io

import openpyxl
import pytest

from dragdata.datagram.discovery import property_name
from dragdata.datagram.extract.tabular import extract_csv, extract_xlsx

from .test_written_values import w  # noqa: F401

COLUMNS = "Txn Date,Value Date,Description,Ref No.,Debit,Credit,Balance"
ENTRIES = ['09/04/2026,09/04/2026,NEFT ASHA STORES,N123,,"50,000.00","1,50,000.00"', '13/04/2026,13/04/2026,UPI BHARAT KIRANA,U412,,"30,090.00","1,80,090.00"']
REMARK = "**This is a computer generated statement and does not need a signature"


def table(*lines):
    return extract_csv("\n".join(lines).encode(), "x.csv", 1000).tables[0]


def sheet(*rows, merge=()):
    book = openpyxl.Workbook()
    for r in rows:
        book.active.append(r)
    for m in merge:
        book.active.merge_cells(m)
    out = io.BytesIO()
    book.save(out)
    return extract_xlsx(out.getvalue(), "x.xlsx", 1000).tables[0]


@pytest.mark.parametrize("above", [
    ["Account Name :,SHREE GANESH TRADERS", "Account No :,XXXX1234", "IFSC :,HDFC0000001", ",,,,,,"],
    ["Account Number,: 1234", "Branch,: Pune", "Period,From 1 to 30 April"],
    ["Shree Ganesh Traders", "14 MG Road", "Pune 411001", "Statement of account"],
    [f"Name{i} :,x{i}" for i in range(20)]])
def test_a_short_statement_below_lines_about_the_account(above):
    t = table(*above, COLUMNS, *ENTRIES)
    assert t.columns == COLUMNS.split(",") and [r["Ref No."] for r in t.rows] == ["N123", "U412"]
    assert "above the header were treated as titles" in t.notes[0]


def test_a_statement_in_excel_with_lines_of_stars():
    stars = ["*" * 8] * 7
    entries = [["09/04/2026", "09/04/2026", "NEFT", "N123", None, 50000, 150000], ["13/04/2026", "13/04/2026", "UPI", "U412", None, 30090, 180090]]
    t = sheet(*[[f"Address line {i}"] for i in range(18)], ["Account No :", 1234], stars, COLUMNS.split(","), stars, *entries)
    assert t.columns == COLUMNS.split(",") and [r["Credit"] for r in t.rows] == [50000, 30090]


def test_a_first_table_is_not_taken_for_lines_about_an_account():
    t = table("item,price", "Salt,20", "Sugar,44", "Oil,150", "date,item,shop,qty", "1/4/2026,Salt,A,3")
    assert t.columns[:2] == ["item", "price"] and len(t.rows) == 5


def test_a_remark_below_a_statement_is_no_entry():
    t = table(COLUMNS, *ENTRIES, REMARK, "Total debits,0,Total credits,2", "Page 1 of 1")
    assert len(t.rows) == 2 and "3 line(s) below the list were left out" in t.notes[0]
    kept = table("name,city,phone,note", "Asha,Pune,1,x", "Bharat,Delhi,2,y", "Chetan,,,")
    assert len(kept.rows) == 3  # a list that does not start with a date can end with a name alone
    assert len(table("due,who,what,note", "1/4/2026,a,b,c", "2/4/2026,a,b,c", "later,d,e,f").rows) == 3
    assert len(table("due,who,what,note", "1/4/2026,a,b,c", "2/4/2026,a,b,c", "later,,,", ",d,e,f").rows) == 4, "one word is no remark"


def test_the_closing_balance_of_a_ledger_is_no_entry():
    t = table("Date,Particulars,Vch No.,Debit,Credit,Balance", '1-Apr-26,Opening Balance,,"10,000.00",,"10,000.00 Dr"',
              '1-Apr-26,To Sales,S1,"1,18,000.00",,"1,28,000.00 Dr"', '9-Apr-26,By Bank,R1,,"50,000.00","78,000.00 Dr"',
              ',Closing Balance,,,"78,000.00",')
    assert [r["Particulars"] for r in t.rows] == ["Opening Balance", "To Sales", "By Bank"]
    assert t.notes == ["The line with the closing balance was left out, because it is no entry"]


def test_a_heading_in_two_lines():
    rows = ["Salt", "120 Pcs", 7200, "80 Pcs", 4800], ["Sugar", "50 Pcs", 1250, "35 Pcs", 875]
    want = ["Item", "Opening Qty", "Opening Value", "Closing Qty", "Closing Value"]
    top = ["Item", "Opening", None, "Closing", None]
    for head in ([["Stock Summary"], top, [None, "Qty", "Value", "Qty", "Value"]], [top, [None, "Qty", "Value", "Qty", "Value"]],
                 [[None, *top[1:]], ["Item", "Qty", "Value", "Qty", "Value"]]):
        t = sheet(*head, *rows)
        assert t.columns == want and len(t.rows) == 2 and t.notes[-1] == "The column names were put together from two lines"
    assert sheet(top, [None, "Qty", "Value", "Qty", "Value"], *rows, merge=("A1:A2", "B1:C1", "D1:E1")).columns == want
    t = table("Item,Opening,,Closing,", ",Qty,Value,Qty,Value", "Salt,120,7200,80,4800")
    assert t.columns == want and t.locations == [{"line": 3}]


def test_one_line_of_names_stays_one():
    assert table("Period,Jan 2026,", "Item,Qty,Value", "Salt,1,20", "Oil,2,300").columns == ["Item", "Qty", "Value"]
    assert sheet(["Name", "City", None], ["Asha", "Pune", "pays late"], ["Bharat", "Delhi", None]).columns == ["Name", "City", "column_3"]
    for head in ("Name:,City,,Age", "Name,City,,Age"):  # a name can end in a colon, and a first record can lack a value
        for first in ("Asha,Pune,pays late,unknown", "Asha,Pune,pays late,"):
            t = table(head, first, "Bharat,Delhi,,50")
            assert t.columns == [*head.split(",")[:2], "column_3", "Age"] and len(t.rows) == 2, (head, first)
    assert sheet(["Name", "City", None, "Age"], ["Asha", "Pune", "pays late", 40], ["Bharat", "Delhi", None, 50]).columns[2] == "column_3"


def test_names_in_another_script():
    assert [property_name(c) for c in ("दर", "ग्राहक का नाम", "राशि (Rs)", "தொகை", "राशि Amount", "Montant réglé", "Amount (Rs)", "#")] == [
        "दर", "ग्राहक_का_नाम", "राशि_Rs", "தொகை", "amount", "montantRGl", "amountRs", "value"]
    assert property_name("राशि (Debit)") != property_name("राशि (Credit)")
    long = [property_name("\u0958" * 61 + end) for end in ("", "\u0915")]  # each letter is written as two
    assert long[0] != long[1] and max(map(len, long)) <= 80


def test_a_file_in_hindi_keeps_its_columns(w):  # noqa: F811
    w.load("items.csv", "क्रम,वस्तु,दर (₹),मात्रा\n1,आटा,₹ 420,15\n2,चीनी,₹ 44,60\n")
    t = next(t for t in w.get("ontology")["object_types"] if any(p["name"] == "दर" for p in t["properties"]))
    assert {p["name"] for p in t["properties"]} == {"क्रम", "वस्तु", "दर", "मात्रा"}
    page = w.call("POST", "explore", {"steps": [{"object_type_id": t["id"], "conditions": [{"property": "दर", "op": "gt", "value": 100}]}]})
    assert [o["title"] for o in page["objects"]] == ["1"]
    w.call("PUT", f"ontology/types/{t['id']}/properties", {"name": "दर", "type": "decimal", "description": "price of one"})
    w.call("PUT", f"ontology/types/{t['id']}/properties", {"name": "नई", "type": "text"}, 422)  # what is added by hand has a plain name
    got = w.call("POST", "sql", {"query": f'SELECT "दर" AS rate FROM "{t["name"]}" ORDER BY 1'})
    assert [r[0] for r in got["rows"]] == [44, 420]
