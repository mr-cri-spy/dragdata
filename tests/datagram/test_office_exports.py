"""Files in the shape that office programs and banks give them. All names and numbers are made up."""
from __future__ import annotations

import io

import openpyxl
import pytest

from dragdata.datagram.discovery import property_name
from dragdata.datagram.extract.tabular import extract_csv, extract_xlsx
from dragdata.datagram.profiling import table_concept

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


SALARY = [["Orbit Plastics"], ["Salary Sheet for October 2026"],
          ["Emp Code", "Employee Name", "Days", "Earnings", None, None, "Deductions", None, "Net Pay"],
          [None, None, None, "Basic", "HRA", "Gross", "PF", "ESI", None],
          ["E001", "Ravi Kale", 26, 15000, 6000, 21000, 1800, 158, 19042], ["E002", "Sana Shaikh", 25.5, 24000, 9600, 33600, 1800, 0, 31800],
          [None, "Total", None, 39000, 15600, 54600, 3600, 158, 50842], ["Prepared by", None, None, "Checked by"], ["Director"]]


def test_a_salary_sheet():
    t = sheet(*SALARY, merge=("D3:F3", "G3:H3"))
    assert t.columns == ["Month", "Emp Code", "Employee Name", "Days", "Earnings Basic", "Earnings HRA", "Earnings Gross", "Deductions PF", "Deductions ESI", "Net Pay"]
    assert [r["Emp Code"] for r in t.rows] == ["E001", "E002"]
    assert any("2 line(s) below the total were left out" in n for n in t.notes) and any("holds totals" in n for n in t.notes)


def test_a_statement_of_purchases_for_gst():
    top = ["GSTIN of supplier", "Invoice Details", None, None, "Place of supply", "Tax Amount", None]
    t = sheet(["Goods and Services Tax - GSTR-2B"], top, [None, "Invoice number", "Invoice Date", "Invoice Value(₹)", None, "Integrated Tax(₹)", "Central Tax(₹)"],
              ["27BBBBB0000B1Z5", "MC/101", "03/10/2026", 118000, "Maharashtra", 0, 9000], ["24CCCCC0000C1Z5", "SY-77", "09/10/2026", 59000, "Goa", 9000, 0],
              merge=("A2:A3", "B2:D2", "E2:E3", "F2:G2"))
    assert t.columns == ["GSTIN of supplier", "Invoice number", "Invoice Date", "Invoice Value(₹)", "Place of supply",
                         "Tax Amount Integrated Tax(₹)", "Tax Amount Central Tax(₹)"] and len(t.rows) == 2


def test_words_below_a_total_that_can_be_records_stay():
    full = [["Asha", "Pune", 10], ["Bharat", "Goa", 20], ["Total", None, 30]]
    assert len(sheet(["Name", "City", "Amount"], *full, ["Chetan", "Delhi", None]).rows) == 3  # two of three cells are no signature
    assert len(sheet(["Name", "City", "Amount"], ["Asha", None, None], *full[1:], ["Chetan", None, None]).rows) >= 3  # others are as short


def test_a_sheet_called_b2b_does_not_hold_bs():
    assert table_concept("GSTR2B_102026 / B2B") == "gstr2" and table_concept("plan b") == "plan" and table_concept("b") == "b"


def test_questions_about_them(w):  # noqa: F811
    book = openpyxl.Workbook()
    for r in SALARY:
        book.active.append(r)
    out = io.BytesIO()
    book.save(out)
    w.dg.upload(w.ws, [("Salary Oct.xlsx", out.getvalue())])
    w.dg.upload(w.ws, [("B2B.csv", b"GSTIN of supplier,Invoice number,Invoice date,Invoice value,Central tax\n"
                                   b"27BBBBB0000B1Z5,MC/101,2026-10-03,118000,9000\n24CCCCC0000C1Z5,SY-77,2026-10-09,59000,0\n")])

    def ask(q):
        return w.call("POST", "ask", {"question": q})["answer"]

    assert ask("total PF").startswith("3,600, from 2 salary record(s)")
    assert all(x in ask("total net pay by employee") for x in ("Ravi Kale: 19,042", "Sana Shaikh: 31,800"))
    assert ask("total central tax").startswith("9,000")
    assert "177,000" not in ask("total sales"), "what suppliers billed is no sale"
    assert "not an answer to the whole question" in ask("employees below reorder level")
    assert "not an answer" not in ask("show all employees")


def workbook(**sheets):
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        page = book.create_sheet(name.replace("_", " "))
        for r in rows:
            page.append(r)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


ABOUT = [["Goods and Services Tax"], ["Financial Year", "2026-27"], ["Tax Period", "October"]]
BILLS = [["Bill No", "Amount"], ["B1", 10], ["B2", 20]]


@pytest.mark.parametrize("name", ["Read_me", "README", "Instructions", "Cover_Page"])
def test_a_sheet_that_explains_the_file_is_no_list(name):
    tables = extract_xlsx(workbook(**{name: ABOUT, "Bills": BILLS}), "x.xlsx", 1000).tables
    assert [t.part for t in tables] == ["Bills"] and any(name.replace("_", " ") in n for n in tables[0].notes)


@pytest.mark.parametrize("sheets", [{"Read_me": BILLS}, {"Credit_Notes": BILLS, "Bills": BILLS}, {"Help_Desk": BILLS, "Bills": BILLS}])
def test_other_sheets_and_the_only_one_are_read(sheets):
    assert len(extract_xlsx(workbook(**sheets), "x.xlsx", 1000).tables) == len(sheets)


def test_a_file_loaded_before_loses_the_type_of_its_read_me(dg, monkeypatch):
    from dragdata.datagram.extract import tabular
    ws, data = dg.workspace(), workbook(Read_me=ABOUT, Bills=BILLS)
    counts = lambda: {t["name"]: t["object_count"] for t in dg.client.get(f"/api/dg/workspaces/{ws}/ontology").json()["object_types"] if t["object_count"]}  # noqa: E731
    with monkeypatch.context() as m:
        m.setattr(tabular, "leave_out_explanations", lambda tables: tables)
        dg.upload(ws, [("GST.xlsx", data)])
    assert len(counts()) == 2
    dg.upload(ws, [("GST.xlsx", workbook(Read_me=ABOUT, Bills=[*BILLS, ["B3", 30]]))])
    assert counts() == {"Bill": 3}
