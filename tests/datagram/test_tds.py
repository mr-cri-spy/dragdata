"""TDS recovery: which tax that customers kept back is missing in the statement, whom to ask, and by when."""
from __future__ import annotations

import base64
import io
import threading
import time
import zipfile
from datetime import date, datetime, timedelta, timezone

import openpyxl
import pytest

from dragdata.datagram import db as T
from dragdata.datagram import tds, tds_api, tds_summary
from dragdata.datagram.cashflow_checks import forget_tds
from dragdata.datagram.extract import ExtractionError
from dragdata.datagram.pipeline import type_id_for
from dragdata.datagram.tds_files import read_books, read_statement, unzip

from .conftest import H

TODAY = date(2026, 12, 24)
HEAD = "Name of Deductor,TAN of Deductor,Section,Transaction Date,Status of Booking,Amount Paid / Credited(Rs.),Tax Deducted(Rs.),TDS Deposited(Rs.)\n"


def _statement(*rows, made="2026-07-10", year="2025-26"):
    got = read_statement("26as.csv", (HEAD + "\n".join(rows)).encode())
    assert not got.unread, got.unread
    return {"kind": "statement", "year": year, "made_on": made, "lines": got.lines, "unread": 0}


def _books(*rows, year="2025-26"):
    got = read_books("tds.csv", ("Date,Party Name,TDS Amount,Invoice No\n" + "\n".join(rows)).encode())
    assert not got.unread, got.unread
    return {"kind": "books", "year": year, "made_on": None, "lines": [line for line in got.lines if line["year"] == year]}


def _states(files, records=(), links=None, today=TODAY):
    got = tds.compare(list(records), files, links or {}, today)
    return got, {(p["customer"], i["invoice"] or i["date"]): i["state"] for p in got["parties"] for i in p["items"]}


# ------------------------------------------------------------------ the calendar
@pytest.mark.parametrize("day,quarter,due,last", [
    ("2024-04-01", 1, "2024-07-31", "2027-03-31"), ("2024-09-30", 2, "2024-10-31", "2027-03-31"),
    ("2024-12-31", 3, "2025-01-31", "2027-03-31"), ("2025-01-01", 4, "2025-05-31", "2028-03-31"),
    ("2026-03-31", 4, "2026-05-31", "2029-03-31")])
def test_the_calendar(day, quarter, due, last):
    d = date.fromisoformat(day)
    assert (tds.quarter(d), tds.report_due(d).isoformat(), tds.fix_by(d).isoformat()) == (quarter, due, last)


def test_one_company_with_two_spellings():
    assert tds.key_of("M/s Asha Traders Pvt. Ltd.") == tds.key_of("ASHA TRADERS PRIVATE LIMITED") != tds.key_of("Asha Foods")


# ------------------------------------------------------------------ reading
def test_the_text_file_of_the_tax_site():
    _, statement, ledger = tds.sample(TODAY)
    got = read_statement("26as.txt", statement)
    assert (len(got.lines), got.years, got.made_on, got.unread) == (7, ["2025-26"], "2026-07-10", [])
    assert "SAMPLE SOFTWARE" in got.owner and "NOT A REAL PAN" not in repr(got)
    line = got.lines[0]
    assert (line["tan"], line["name"], line["section"], line["date"], line["status"], line["tds"], line["paid"]) == (
        "DEMA10001K", "Kaveri Retail Private Limited", "194J", "2025-05-12", "F", 50_000, 500_000)
    assert line["at"]["line"] > 5
    assert [(x["customer"], x["tds"], x["invoice_ref"]) for x in read_books("l.csv", ledger).lines][0] == ("Kaveri Retail Pvt Ltd", 50_000, "TD-101")


def test_other_parts_of_the_statement_are_left_out_and_said():
    text = tds.sample(TODAY)[1].decode() + (
        "\n^PART-VI - Details of Tax Collected at Source^\nSr. No.^Name of Collector^TAN of Collector^^^^^Total^Total^Total\n"
        "1^SOME DEALER^DEMF10006F^^^^^100.00^1.00^1.00\n^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^Amount^Tax Deducted^TDS Deposited\n"
        "^1^206C^05-May-2025^F^01-Aug-2025^-^100.00^1.00^1.00\n")
    got = read_statement("26as.txt", text.encode())
    assert len(got.lines) == 7 and any("Part VI" in n for n in got.notes)


def _site(*blocks, year="Tax Year", value="2026-27", part="PART-I - Details of Tax Deducted at Source", below=""):
    """A made-up file, laid out as public descriptions of the tax site's text file show it."""
    text = f"^Form 26AS^\r\n\r\nFile Creation Date^Permanent Account Number (PAN)^Current Status of PAN^{year}^Name of Assessee^Address Line 1^Statecode^Pin Code\r\n" \
           f"26-07-2027^NOT A REAL PAN^ACTIVE^{value}^   MADE UP TRADERS^1 A ROAD^KERALA^600001\r\n\r\n^{part}^\r\n" \
           "Sr. No.^Name of Deductor^TAN of Deductor^^^^^Total Amount Paid / Credited(Rs.)^Total Tax Deducted(Rs.)^Total TDS Deposited(Rs.)\r\n"
    for n, (tan, total, lines) in enumerate(blocks, start=1):
        text += f"{n}^MADE UP {n} LIMITED^{tan}^^^^^{total}^\r\n^Sr. No.^Section^Transaction Date^Status of Booking^Date of Booking^Remarks^" \
                "Amount Paid / Credited(Rs.)^Tax Deducted(Rs.)^TDS Deposited(Rs.)\r\n" + "".join(f"^{k}^{x}^\r\n" for k, x in enumerate(lines, start=1)) + "\r\n"
    return read_statement("26as.txt", (text + below).encode())


TWO = (("DEMA10001K", "150000.00^15000.00^15000.00", ["1027^08-May-2026^F^15-Aug-2026^-^100000.00^10000.00^10000.00",
                                                        "1027^08-Jun-2026^F^15-Aug-2026^G^(50000.00)^(5000.00)^(5000.00)",
                                                        "1027^08-Jun-2026^O^15-Aug-2026^-^100000.00^10000.00^10000.00"]),
       ("DEMB10002S", "50000.00^5000.00^0.00", ["1024^31-Mar-2027^U^20-May-2027^-^50000.00^5000.00^0.00"]))
ALL = "^Gross Total Across Deductor(s)^^^^^^{}^\r\n"
ADD_UP = "The lines add up to the totals that the statement shows"


@pytest.mark.parametrize("year,value", [("Tax Year", "2026-27"), ("Financial Year^Assessment Year", "2026-2027^2027-2028")])
def test_the_lines_add_up_to_the_totals_of_the_statement(year, value):
    got = _site(*TWO, year=year, value=value, below=ALL.format("200000.00^20000.00^15000.00"))
    assert (got.years, got.made_on, got.owner, got.unread, got.notes) == (["2026-27"], "2027-07-26", "MADE UP TRADERS", [], [ADD_UP])
    assert [(x["tan"], x["section"], x["status"], x["tds"]) for x in got.lines] == [
        ("DEMA10001K", "1027", "F", 10_000), ("DEMA10001K", "1027", "F", -5_000), ("DEMA10001K", "1027", "O", 10_000), ("DEMB10002S", "1024", "U", 5_000)]


def test_a_difference_from_a_total_is_a_line_that_cannot_be_read():
    (tan, _, lines), second = TWO
    got = _site((tan, "150000.00^15500.00^15000.00", lines), second, below=ALL.format("200000.00^20500.00^15000.00"))
    assert len(got.lines) == 4 and got.unread == ["line 8: the total tax deducted is 15,500.00, but the lines of this customer add up to 15,000.00"]  # said once
    assert ADD_UP not in got.notes
    # A customer of which the file shows only the total: nothing of it may count as not reported.
    assert ["add up to 0.00" in u for u in _site(second, (tan, "150000.00^15000.00^15000.00", [])).unread] == [True]
    # A whole customer is gone, and only the last line shows it.
    assert _site(second, below=ALL.format("200000.00^20000.00^15000.00")).unread == [
        "line 12: the total tax deducted is 20,000.00, but the lines of all customers add up to 5,000.00"]


def test_a_total_that_was_not_compared_is_not_said_to_agree():
    (tan, _, lines), second = TWO
    got = _site((tan, "150000.00^15000.00", lines), second)  # two amounts below three headings: which is missing is not known
    assert not got.unread and not got.notes
    broken = [lines[0].replace("^10000.00^10000.00", "^abc^10000.00"), *lines[1:]]
    got = _site((tan, "150000.00^15000.00^15000.00", broken), second, below=ALL.format("200000.00^20000.00^15000.00"))
    assert got.unread == ["line 10: no tax that can be read"] and not got.notes  # not said a second time as a difference


def test_agreement_is_said_only_of_lines_that_are_used():
    (tan, total, lines), second = TWO
    got = _site((tan, total, [lines[0].replace("08-May-2026", ""), *lines[1:]]), second)
    assert len(got.lines) == 3 and got.unread == ["line 10: no date"] and not got.notes
    got = _site(*TWO, below=ALL.format("200000.00^20000.00"))
    assert not got.unread and got.notes == ["The total of all customers could not be compared with the lines"]


def test_a_difference_of_exactly_one_rupee():
    lines = [f"1027^0{n}-May-2026^F^15-Aug-2026^-^100001.00^{tds}^{tds}" for n, tds in ((1, "10000.10"), (2, "10000.20"))]
    assert _site(("DEMA10001K", "200002.00^20000.80^20000.80", lines)).notes == [ADD_UP]
    assert ["20,001.30" in u for u in _site(("DEMA10001K", "200002.00^20001.30^20000.30", lines)).unread] == [True]


def test_a_customer_whose_name_begins_like_a_total():
    text = "Sr. No.^Name of Deductor^TAN of Deductor^Total Tax Deducted(Rs.)\n1^ASHA LTD^DEMA10001K^10.00\n^Section^Transaction Date^Tax Deducted(Rs.)\n" \
           "^1027^08-May-2026^10.00\n2^GROSS TOTAL FITNESS LTD^DEMB10002S^20.00\n^1027^09-May-2026^20.00\n"
    got = read_statement("s.txt", text.encode())
    assert [(x["tan"], x["name"], x["tds"]) for x in got.lines] == [("DEMA10001K", "ASHA LTD", 10), ("DEMB10002S", "GROSS TOTAL FITNESS LTD", 20)]
    assert not got.unread and got.notes == [ADD_UP]


def test_a_tan_in_the_first_column_and_an_amount_that_the_lines_do_not_have():
    text = "TAN of Deductor^Name of Deductor^Total Tax Deducted^Total TDS Deposited\nDEMA10001K^Asha^100^100\n^Section^Transaction Date^Tax Deducted\n^1027^08-May-2026^{}\n"
    got = read_statement("s.txt", text.format(100).encode())
    assert [(x["tan"], x["tds"]) for x in got.lines] == [("DEMA10001K", 100)] and not got.unread and not got.notes  # TDS deposited was not compared
    assert ["tax deducted" in u for u in read_statement("s.txt", text.format(90).encode()).unread] == [True]


@pytest.mark.parametrize("part", ["PART-II-Details of Tax Deducted at Source for Form No. 121",
                                  "PART-IV-Details of Tax Deducted at Source on transfer of Virtual Digital Asset (For Seller)"])
def test_parts_of_the_new_act_that_are_not_ordinary_tds(part):
    got = _site(*TWO, part=part)
    assert not got.lines and not got.unread and "not about ordinary TDS" in got.notes[0]


def test_a_statement_in_a_workbook():
    book = openpyxl.Workbook()
    for row in [["Form 26AS"], [], HEAD.strip().split(","), ["Asha Ltd", "DEMA10001K", "194C", date(2025, 5, 3), "F", 1000, 20, 20]]:
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    line = read_statement("26as.xlsx", out.getvalue()).lines[0]
    assert (line["date"], line["tds"], line["at"]["row"]) == ("2025-05-03", 20, 4)


def test_lines_that_cannot_be_read_are_said():
    got = read_statement("s.csv", (HEAD + "Asha,DEMA10001K,194C,03-May-2025,F,1000,abc,20\nAsha,DEMA10001K,194C,soon,F,1000,20,20\n"
                                   "Bose,,194C,03-May-2025,F,1000,20,20\n").encode())
    assert not got.lines and [u.split(":")[0] for u in sorted(got.unread)] == ["line 2", "line 3", "line 4"]
    assert "no TAN" in sorted(got.unread)[2]


@pytest.mark.parametrize("name,data,word", [("26as.pdf", b"%PDF", "PDF"), ("x.csv", b"a,b\n1,2\n", "No table"),
                                            ("x.xlsx", b"nothing", "Office"), ("x.txt", b"a\x00b", "")])
def test_files_that_are_refused(name, data, word):
    with pytest.raises(ExtractionError) as e:
        read_statement(name, data)
    assert word in e.value.message


def test_a_sheet_that_breaks_while_it_is_read():
    book, whole, broken = openpyxl.Workbook(), io.BytesIO(), io.BytesIO()
    book.active.append(["Date"])
    book.save(whole)
    with zipfile.ZipFile(whole) as old, zipfile.ZipFile(broken, "w") as new:
        for name in old.namelist():
            new.writestr(name, b"<worksheet><sheetData><row>" if "sheet1" in name else old.read(name))
    with pytest.raises(ExtractionError):
        read_statement("x.xlsx", broken.getvalue())


def test_an_unread_sum_on_the_other_side_of_the_ledger():
    got = read_books("b.csv", b"Date,Customer,Debit,Credit\n2025-05-02,Asha,0.00,?\n2025-05-02,Asha,0.00,20\n")
    assert len(got.unread) == 1 and [x["tds"] for x in got.lines] == [-20]


def test_a_ledger_from_tally():
    got = read_books("ledger.csv", b"TDS Receivable\n1-Apr-2025 to 31-Mar-2026\nDate,Particulars,,Vch Type,Debit,Credit\n"
                     b"1-May-2025,To,Asha Ltd,Journal,\"1,500.00\",\n13-May-2025,By,Asha Ltd,Journal,,500.00\n,Closing Balance,,,,1000.00\n")
    assert [(x["customer"], x["tds"], x["date"]) for x in got.lines] == [("Asha Ltd", 1500, "2025-05-01"), ("Asha Ltd", -500, "2025-05-13")]


# ------------------------------------------------------------------ comparing
def test_what_each_sum_is():
    files = [_books("2025-05-02,Asha Ltd,100,A1", "2025-08-02,Asha Ltd,200,A2", "2025-11-02,Bose & Co,300,B1", "2025-12-02,Bose & Co,400,B2"),
             _statement("ASHA LIMITED,DEMA10001K,194C,02-May-2025,F,5000,100,100", "BOSE AND CO,DEMB10002S,194C,02-Nov-2025,U,5000,300,300",
                        "BOSE AND CO,DEMB10002S,194C,02-Dec-2025,F,5000,400,150")]
    got, states = _states(files)
    assert states == {("Asha Ltd", "A1"): "found", ("Asha Ltd", "A2"): "missing", ("Bose & Co", "B1"): "not_final", ("Bose & Co", "B2"): "not_final"}
    assert got["totals"]["ask"] == 900 and got["totals"]["found"] == 100
    assert got["parties"][0]["customer"] == "Bose & Co"  # most to ask first


def test_nobody_is_asked_too_early():
    book, new = "2026-05-02,Asha Ltd,100,A1", "2026-11-02,Asha Ltd,100,A2"
    files = [_books(book, new, year="2026-27")]
    assert set(_states(files)[1].values()) == {"no_statement", "early"}
    old = {"kind": "statement", "year": "2026-27", "made_on": "2026-07-20", "lines": [], "unread": 0}
    assert _states([*files, old])[1] == {("Asha Ltd", "A1"): "refresh", ("Asha Ltd", "A2"): "early"}
    assert _states([*files, {**old, "made_on": "2026-12-20"}])[1][("Asha Ltd", "A1")] == "missing"


def test_one_line_for_several_invoices_and_one_line_used_once():
    files = [_books("2025-05-02,Asha Ltd,100,A1", "2025-06-02,Asha Ltd,150,A2", "2025-08-02,Asha Ltd,70,A3", "2025-08-20,Asha Ltd,70,A4"),
             _statement("ASHA LTD,DEMA10001K,194C,30-Jun-2025,F,9000,250,250", "ASHA LTD,DEMA10001K,194C,02-Aug-2025,F,900,70,70")]
    assert _states(files)[1] == {("Asha Ltd", "A1"): "found", ("Asha Ltd", "A2"): "found", ("Asha Ltd", "A3"): "found", ("Asha Ltd", "A4"): "missing"}


def test_a_line_that_was_taken_back_shows_nothing():
    files = [_books("2025-05-02,Asha Ltd,100,A1"), _statement("ASHA LTD,DEMA10001K,194C,02-May-2025,F,5000,100,100", "ASHA LTD,DEMA10001K,194C,02-May-2025,F,-5000,-100,-100")]
    assert _states(files)[1] == {("Asha Ltd", "A1"): "missing"}


def test_a_short_payment_nobody_booked_and_a_name_nobody_knows():
    records, statement, ledger = tds.sample(TODAY)
    files = [{"kind": "statement", "year": "2025-26", "made_on": "2026-07-10", "unread": 0, "lines": read_statement("s.txt", statement).lines},
             {"kind": "books", "year": "2025-26", "made_on": None, "lines": read_books("b.csv", ledger).lines}]
    got, states = _states(files, records)
    assert {k[1] for k, v in states.items() if v == "missing"} == {"TD-103", "TD-105", "TD-108"} and states[("Nilgiri Foods Limited", "TD-107")] == "not_final"
    item = next(i for p in got["parties"] for i in p["items"] if i["invoice"] == "TD-105")
    assert item["from"] == "short_payment" and item["why"] and len(item["evidence"]) >= 2
    assert (got["totals"]["ask"], got["totals"]["found"]) == (195_000, 150_000)
    unknown = {u["name"]: u for u in got["unknown"]}
    assert unknown["DBT INFRA PROJECTS LIMITED"]["maybe"][0]["customer"] == "Deccan Buildtech" and not unknown["SAMPLE BANK LIMITED"]["maybe"]
    deccan = next(p for p in got["parties"] if p["customer"] == "Deccan Buildtech")
    assert deccan["maybe"] == [{"tan": "DEMD10004D", "name": "DBT INFRA PROJECTS LIMITED"}]
    # Once a person says who it is, the customer need not be asked.
    after, states = _states(files, records, {"DEMD10004D": "Deccan Buildtech", "DEME10005B": ""})
    assert states[("Deccan Buildtech", "TD-108")] == "found" and not after["unknown"] and after["ignored"][0]["tan"] == "DEME10005B"


def test_the_letter_says_only_what_the_files_say():
    files = [_books("2025-08-02,Asha Ltd,200,A2", "2026-02-02,Asha Ltd,300,A3"), _statement("ASHA LTD,DEMA10001K,194C,02-Feb-2026,U,5000,300,300")]
    out = tds.letter(_states(files)[0]["parties"][0], "2026-07-10")
    assert "Form 26AS" in out["subject"] and "500" in out["subject"]
    for part in ("Invoice A2 of 2 Aug 2025 (Q2)", "Invoice A3 of 2 Feb 2026 (Q4)", "31 Mar 2028", "Form 16A", "10 Jul 2026"):
        assert part in out["message"]


def test_entries_that_take_back_others():
    # The entry for A2 is taken back by its number, and not A1 with the same sum. A part of A3 is taken back.
    files = [_books("2025-05-02,Asha Ltd,100,A1", "2025-06-02,Asha Ltd,100,A2", "2025-06-09,Asha Ltd,-100,A2", "2025-06-10,Asha Ltd,500,A3",
                    "2025-06-11,Asha Ltd,-200,A3"), _statement("ZENITH,DEMZ10009Z,194C,02-May-2025,F,5000,7,7")]
    got, states = _states(files)
    assert states == {("Asha Ltd", "A1"): "missing", ("Asha Ltd", "A3"): "missing"} and got["totals"]["ask"] == 400
    # An entry for an invoice that is known takes back nothing of another one, also when that one was booked a year before.
    late = [_books("2025-03-02,Asha Ltd,100,A1", year="2024-25"), _books("2025-05-02,Asha Ltd,100,B1", "2025-05-09,Asha Ltd,-100,A1"), files[1]]
    assert set(_states(late)[1]) == {("Asha Ltd", "B1")}
    records = _paid_short("C1", "Asha Ltd", "2025-05-02", 1_000, 1_000)
    files[0] = _books("2025-05-02,Asha Ltd,100,B1", "2025-05-09,Asha Ltd,-100,C1")
    assert set(_states(files, records)[1]) == {("Asha Ltd", "B1")}
    # A number that is not known here can be that of a credit note.
    assert not _states(files)[1]
    # The statement shows 1,000 and then takes 400 back: it does not show 1,000.
    files = [_books("2025-05-02,Asha Ltd,1000,A1"), _statement("ASHA LTD,DEMA10001K,194C,02-May-2025,F,9000,1000,1000",
                                                               "ASHA LTD,DEMA10001K,194C,02-May-2025,F,-4000,-400,-400")]
    got, states = _states(files)
    assert states == {("Asha Ltd", "A1"): "missing"} and got["parties"][0]["extra_sum"] == 600 and got["parties"][0]["extra"][0]["less"]


def _paid_short(number, customer, day, whole, paid):
    return [{"record_type": "invoice", "external_id": number, "source_file": "s.csv", "origin": "imported", "attributes": {
                "invoice_number": number, "customer": customer, "invoice_amount": whole, "invoice_date": day, "due_date": day}},
            {"record_type": "payment", "external_id": "R" + number, "source_file": "r.csv", "origin": "imported", "attributes": {
                "payment_ref": "R" + number, "invoice_ref": number, "customer": customer, "payment_amount": paid, "payment_date": day}}]


def test_a_booked_sum_hides_only_its_own_short_payment():
    records = _paid_short("A", "Asha Ltd", "2025-05-02", 10_000, 9_000) + _paid_short("B", "Asha Ltd", "2025-05-03", 10_000, 9_000)
    empty = {"kind": "statement", "year": "2025-26", "made_on": "2026-07-10", "lines": [], "unread": 0}
    assert set(_states([empty, _books("2025-05-02,Asha Ltd,1000,A")], records)[1]) == {("Asha Ltd", "A"), ("Asha Ltd", "B")}
    # Without a number it is one of the two, and the other is still not booked.
    assert _states([empty, _books("2025-05-20,Asha Ltd,1000,")], records)[0]["totals"]["ask"] == 2_000
    # A sum of another year is not this one, and one that was taken back is none.
    assert _states([empty, _books("2024-05-20,Asha Ltd,1000,", year="2024-25")], records)[0]["totals"]["missing"] == 2_000
    assert _states([empty, _books("2025-05-20,Asha Ltd,1000,", "2025-05-21,Asha Ltd,-1000,")], records)[0]["totals"]["ask"] == 2_000


def test_a_statement_with_lines_left_out_shows_nothing_to_be_missing():
    files = [_books("2025-05-02,Asha Ltd,100,A1"), {**_statement("BOSE,DEMB10002S,194C,02-May-2025,F,5000,7,7"), "unread": 2}]
    assert _states(files)[1] == {("Asha Ltd", "A1"): "unread"} and not _states(files)[0]["totals"]["ask"]


def test_another_name_with_the_total_of_a_quarter():
    files = [_books("2025-05-02,Asha Ltd,100,A1", "2025-06-02,Asha Ltd,150,A2"), _statement("ZENITH,DEMZ10009Z,194C,30-Jun-2025,U,9000,250,250")]
    got = _states(files)[0]
    assert got["parties"][0]["maybe"] == [{"tan": "DEMZ10009Z", "name": "ZENITH"}] and got["unknown"][0]["problem"]
    files[1] = _statement("ZENITH,DEMZ10009Z,194C,30-Jun-2025,F,9000,250.50,250.50")
    assert _states(files)[0]["parties"][0]["maybe"]


def test_a_line_that_is_not_in_the_books_says_when_it_cannot_be_claimed():
    files = [_books("2025-05-02,Asha Ltd,100,A1"), _statement("ASHA LTD,DEMA10001K,194C,02-May-2025,U,9000,200,200", "ASHA LTD,DEMA10001K,194C,03-May-2025,F,9000,300,300")]
    assert [bool(c["problem"]) for c in _states(files)[0]["parties"][0]["extra"]] == [True, False]


def test_many_equal_sums_are_matched_quickly_and_nearest_first():
    n = 4_000
    files = [{"kind": "books", "year": "2025-26", "made_on": None, "lines": [
                {"customer": "Asha", "date": "2025-05-02", "year": "2025-26", "tds": 100.0, "invoice_ref": f"A{i}", "file": "b", "at": {"line": i}} for i in range(n)]},
             {"kind": "statement", "year": "2025-26", "made_on": "2026-07-10", "unread": 0, "lines": [
                {"tan": "DEMA10001K", "name": "ASHA", "section": "194C", "date": "2025-05-03", "year": "2025-26", "status": "F", "booked_on": None,
                 "paid": 1.0, "tds": 100.0, "deposited": 100.0, "file": "s", "at": {"line": i}} for i in range(n - 1)]}]
    start = time.monotonic()
    assert sorted(_states(files)[1].values()).count("found") == n - 1
    assert time.monotonic() - start < 5
    assert sorted(tds._nearest([(10, 0), (20, 1)], [(19, 0), (900, 1)])) == [(1, 0)]
    assert sorted(tds._nearest([(10, 0), (20, 1)], [(19, 0), (30, 1)])) == [(0, 1), (1, 0)]


# ------------------------------------------------------------------ the API
class Tax:
    def __init__(self, dg):
        self.dg, self.c, self.ws = dg, dg.client, dg.workspace("Client one")

    def call(self, method, path, status=200, client=None, headers=None, **kw):
        r = (client or self.c).request(method, f"/api/dg/workspaces/{self.ws}/cashflow/tds{path}", headers={**H, **(headers or {})}, **kw)
        assert r.status_code == status, r.text
        return r.json() if "json" in r.headers.get("content-type", "") else r.content

    def put_file(self, kind, name, data, status=200, step="", **kw):
        return self.call("POST", f"/files{step}?kind={kind}&filename={name}", status, content=data, **kw)


@pytest.fixture
def t(dg):
    return Tax(dg)


def _paper(t):
    """Each table of the working paper, as rows by the names of the columns."""
    book = openpyxl.load_workbook(io.BytesIO(t.call("GET", "/report.xlsx")))
    out = {}
    for sheet in book:
        head, *rows = sheet.iter_rows(values_only=True)
        out[sheet.title] = [dict(zip(head, row, strict=True)) for row in rows]
    return out


# A made-up statement in a zip file, as the tax site gives it. Python cannot make such a file.
OPENS = "01042010"  # its password, a made-up day
ZIP = base64.b64decode(
    "UEsDBBQACQAIALKwmF3tnkVQOwEAACECAAATAAAAQUJDREUxMjM0Ri0yMDI1LnR4dJlRVEec5U6Sd4O5i8HEywYdmOZw5Y84EDXuW7Cr0qaKz+sTY9EdUi"
    "UqBtAOADeRgg8AFEqhFAfjvvh7GniFtvdyeYQvFn9/jaHgkovH1gp8w5YJM/h5+KoJ+m6r3vgbtxRGWIVb0/EyrZdFTIFfKStBKWX6ydQVEZuRDt7FThNV"
    "WEiQ4HdXtvhRUxIbZ1KIYALDJqVR+1KFTnOMAXi7YMWiWm6DINeAPVjWlQzgheuuOIrAwOVj4pZNtDs7NEMx/Li/vTBcWkhzi7X6Ik8ZS2F7kRCyUi2NuJ"
    "M0oPQAx8eyn+ZbkhMpk6Zt0MDlsYV9PSomQm4GEtEkr0xbr7C8QRckcI3dwlUaKdgPb6tkZOjfyPkIFyHPlWoSse8FhQwPD6gcThKGTtZY3BVZTRKU1Qep"
    "iMKBYVYtbmW6glBLBwjtnkVQOwEAACECAABQSwECHgMUAAkACACysJhd7Z5FUDsBAAAhAgAAEwAAAAAAAAABAAAApIEAAAAAQUJDREUxMjM0Ri0yMDI1Ln"
    "R4dFBLBQYAAAAAAQABAEEAAAB8AQAAAAA=")


def test_the_zip_file_of_the_tax_site(t):
    url = "/files{}?kind=statement&filename=ABCDE1234F.zip"
    assert "has a password" in t.call("POST", url.format("/preview"), 423, content=ZIP)["detail"]
    assert "does not open" in t.call("POST", url.format("/preview"), 423, content=ZIP, headers={"x-file-password": OPENS[::-1]})["detail"]
    key = {"x-file-password": OPENS}
    got = t.call("POST", url.format("/preview"), content=ZIP, headers=key)
    assert (got["filename"], got["lines"], got["tds"], got["made_on"], got["years"]) == ("PAN-2025.txt", 1, 100, "2026-07-10", ["2025-26"])
    t.call("POST", url.format(""), content=ZIP, headers=key)
    assert [f["source_file"] for f in t.call("GET", "")["files"]] == ["PAN-2025.txt"]
    with t.dg.rt.engine.connect() as conn:
        assert OPENS not in str(conn.execute(T.audit_events.select()).all())


def test_a_statement_finds_its_client(t):
    def ask(client, data=ZIP, status=200, **headers):
        r = client.post("/api/dg/tds/files/preview?filename=ABCDE1234F.zip", content=data, headers={**H, **headers})
        assert r.status_code == status, r.text
        return r.json()
    key = {"x-file-password": OPENS}
    ask(t.c, status=423)
    got = ask(t.c, **key)
    assert (got["owner"], got["filename"], got["tds"], got["client"], got["replaces"]) == ("SAMPLE (MADE UP)", "PAN-2025.txt", 100, None, [])
    t.ws = t.dg.workspace("Sample (made up) Pvt. Ltd.")
    t.call("POST", "/files?kind=statement&filename=a.zip", content=ZIP, headers=key)
    got = ask(t.c, **key)
    assert got["client"] == {"id": t.ws, "name": "Sample (made up) Pvt. Ltd."} and [x["year"] for x in got["replaces"]] == ["2025-26"]
    # Nobody learns of a client that they may not change.
    viewer = t.dg.new_user("v@example.com")
    assert t.c.post(f"/api/dg/workspaces/{t.ws}/members", json={"email": "v@example.com", "role": "viewer"}, headers=H).status_code == 200
    assert (ask(viewer, **key)["client"], ask(viewer, **key)["same_name"]) == (None, 0)
    t.dg.workspace("SAMPLE (MADE UP)")
    assert (ask(t.c, **key)["client"], ask(t.c, **key)["same_name"]) == (None, 2)
    t.c.cookies.clear()
    ask(t.c, status=401, **key)


def _zip(how=zipfile.ZIP_DEFLATED, **files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", how) as box:
        for name, text in files.items():
            box.writestr(name.replace("_", "."), text)
    return out.getvalue()


def test_zip_files_that_are_refused(monkeypatch):
    assert unzip("a.zip", _zip(a_txt="x", readme_pdf="y"), "not needed") == ("a.txt", b"x")
    damaged = bytearray(_zip(a_txt="hello " * 50))
    damaged[40] ^= 255
    monkeypatch.setattr("dragdata.datagram.tds_files.MAX_ZIPPED", 1000)
    for data, code in ((_zip(a_txt="x", b_csv="y"), "UNSUPPORTED"), (_zip(a_pdf="x"), "UNSUPPORTED"), (_zip(zipfile.ZIP_LZMA, a_txt="x"), "UNSUPPORTED"), (b"PK", "CORRUPT_FILE"),
                       (bytes(damaged), "CORRUPT_FILE"), (_zip(a_txt="0" * 1001), "RESOURCE_LIMIT")):
        with pytest.raises(ExtractionError) as got:
            unzip("a.zip", data, "")
        assert got.value.code == code


def test_what_to_do_next():
    def step(ask, asked=None, made="2026-07-10", fix_by="2027-03-31"):
        return tds.next_step({"ask": ask, "fix_by": fix_by}, made, asked, TODAY)
    long_ago, lately = date(2026, 11, 1), date(2026, 12, 10)
    assert step(0) == ("", None) and step(100) == ("write", None) and step(100, fix_by=None) == ("too_late", None)
    assert step(100, (lately, 100)) == ("wait", date(2026, 12, 31))
    assert step(100, (long_ago, 100)) == ("check", None)  # the statement is older than the letter
    assert step(100, (long_ago, 100), made="2026-11-21") == ("check", None)
    assert step(100, (long_ago, 100), made="2026-11-22") == ("remind", None)
    assert step(250, (lately, 100)) == ("write", None)  # more is missing since


def test_a_reminder_when_a_newer_statement_still_does_not_show_it(t):
    today = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    paid = today - timedelta(days=400)
    t.put_file("books", "b.csv", f"Date,Party Name,TDS Amount,Invoice No\n{paid},Asha Ltd,100,A1\n{paid},Asha Ltd,70,A2\n")
    other = f"BOSE,DEMB10002S,194C,{paid},F,5000,7,7\n"
    t.call("POST", f"/files?kind=statement&filename=s.csv&made_on={today - timedelta(days=60)}", content=HEAD + other)
    who = {"customer": "Asha Ltd", "year": tds.year_of(paid)}
    first = t.call("GET", "/letter", params=who)
    assert "eminder" not in str(first)
    t.call("POST", "/asked", json={**who, "amount": first["amount"], "letter_id": first["letter_id"]})

    def todo():
        return [(p["client"], p["customer"], p["ask"], p["next"], p["times"]) for p in t.c.get("/api/dg/tds/clients").json()["todo"]]
    assert todo() == [("Client one", "Asha Ltd", 170, "wait", 1)]
    with t.dg.rt.engine.begin() as conn:
        conn.execute(T.tds_asks.update().values(asked_at=T.now() - timedelta(days=30)))
        forget_tds(conn, t.ws)
    assert todo()[0][3] == "check"
    old = t.call("GET", "")["files"]
    over = next(f["id"] for f in old if f["kind"] == "statement")
    row = f"ASHA LTD,DEMA10001K,194C,{paid},F,5000,100,100\n"
    t.call("POST", f"/files?kind=statement&filename=s2.csv&over={over}&made_on={today - timedelta(days=1)}", content=HEAD + other + row)
    assert todo() == [("Client one", "Asha Ltd", 70, "remind", 1)]
    mine = t.c.get("/api/dg/tds/clients").json()["items"][0]
    assert mine["put_right"] == 100
    again = t.call("GET", "/letter", params=who)
    assert again["subject"].startswith("Reminder: ") and "reminder of our letter of" in again["message"] and "A1" not in again["message"]
    paper = _paper(t)["To ask"][0]
    assert (paper["Customer"], paper["Ask for"], paper["Asked for"], paper["Next"]) == ("Asha Ltd", 70, 170, "Send a reminder")


def test_the_day_of_a_statement_above_its_table():
    got = read_statement("a.csv", ("Data updated till 9-Jun-2025\n" + HEAD + "ASHA LTD,DEMA10001K,194C,02-May-2024,F,5000,(100.00),(100.00)\n").encode())
    assert got.made_on == "2025-06-09" and got.lines[0]["tds"] == -100


def test_from_files_to_a_letter(t):
    t.call("POST", "/demo")
    t.call("POST", "/demo", 409)
    got = t.call("GET", "")
    assert got["totals"]["ask"] == 195_000 and len(got["files"]) == 2 and got["invoices"] == 8
    party = next(p for p in got["parties"] if p["customer"].startswith("Kaveri"))
    who = {"customer": party["customer"], "year": party["year"]}
    assert "TD-103" in t.call("GET", "/letter", params=who)["message"]
    letter = t.call("GET", "/letter", params=who)
    sent = {**who, "amount": letter["amount"], "letter_id": letter["letter_id"]}
    t.call("POST", "/asked", json=sent)
    t.call("POST", "/asked", json=sent)  # a second press keeps one entry
    party = next(p for p in t.call("GET", "")["parties"] if p["customer"].startswith("Kaveri"))
    assert len(party["asked"]) == 1 and party["asked"][0]["amount"] == 60_000 and party["asked"][0]["by"] == "Admin"
    t.call("PUT", "/deductors/DEMD10004D", json={"customer": "Deccan Buildtech"})
    t.call("PUT", "/deductors/DEMZ99999Z", 404, json={"customer": "Deccan Buildtech"})
    assert t.call("GET", "")["totals"]["ask"] == 125_000
    t.call("GET", "/letter", 409, params={"customer": "Deccan Buildtech", "year": party["year"]})
    t.call("DELETE", "/deductors/DEMD10004D")
    t.call("DELETE", "/deductors/DEMD10004D", 404)
    rows = _paper(t)["All sums"]
    assert sum(r["TDS"] for r in rows if r["Result"] in ("Not reported", "Reported, not final")) == 195_000
    mine = t.c.get("/api/dg/tds/clients").json()
    assert mine["closed"] == 0 and [(c["name"], c["ask"], c["customers"], c["not_asked"], c["example"]) for c in mine["items"]] == [("Client one", 195_000, 4, 3, True)]


def test_a_newer_statement_takes_the_place_of_the_old_one(t):
    row = "ASHA LTD,DEMA10001K,194C,02-May-2025,F,5000,100,100\n"
    first = t.put_file("statement", "a.csv", HEAD + row, step="/preview")
    assert (first["lines"], first["tds"], first["years"], first["replaces"]) == (1, 100, ["2025-26"], []) and not t.call("GET", "")["files"]
    assert "which day" in t.put_file("statement", "a.csv", HEAD + row, 422)["detail"]
    t.call("POST", f"/files?kind=statement&filename=a.csv&made_on={date.today().replace(year=date.today().year + 1, day=1)}", 422, content=HEAD + row)
    t.call("POST", "/files?kind=statement&filename=a.csv&made_on=2026-07-01", content=HEAD + row)
    two = HEAD + row + row.replace("100,100", "50,50")
    old = t.put_file("statement", "b.csv", two, step="/preview")["replaces"][0]
    assert old["source_file"] == "a.csv"
    # Someone who did not see that a file is replaced does not replace it.
    assert "since you looked" in t.call("POST", "/files?kind=statement&filename=b.csv&made_on=2026-07-02", 409, content=two)["detail"]
    t.call("POST", f"/files?kind=statement&filename=b.csv&made_on=2026-07-02&over={old['id']}", content=two)
    files = t.call("GET", "")["files"]
    assert [(f["source_file"], f["lines"], f["tds"]) for f in files] == [("b.csv", 2, 150)]
    t.call("DELETE", f"/files/{files[0]['id']}")
    t.call("DELETE", f"/files/{files[0]['id']}", 404)


def test_the_example_never_reaches_cashflow(t):
    t.call("POST", "/demo")
    assert t.dg.count(T.cashflow_records) == 0 and t.dg.count(T.objects) == 0
    # The first real file takes the place of the whole example.
    row = "BOSE LTD,DEMB10002S,194C,02-May-2024,F,5000,100,100\n"
    t.call("POST", "/files?kind=statement&filename=ABCDE1234F_26AS.csv&made_on=2026-07-01", content=HEAD + row)
    got = t.call("GET", "")
    assert [f["source_file"] for f in got["files"]] == ["PAN_26AS.csv"] and got["invoices"] == 0 and got["unknown"][0]["name"] == "BOSE LTD"
    t.call("DELETE", f"/files/{got['files'][0]['id']}")
    t.call("POST", "/demo")
    t.call("DELETE", f"/files/{t.call('GET', '')['files'][0]['id']}")
    assert t.dg.count(T.tds_files) == 0


@pytest.mark.parametrize("name,kept", [("ABCDE1234F2025.csv", "PAN2025.csv"), ("26ASabcde1234f.csv", "26ASPAN.csv"), ("x_ABCDE1234Fq1.csv", "x_PANq1.csv"), ("26as-2025.csv", "26as-2025.csv")])
def test_a_pan_in_a_file_name_is_not_kept(t, name, kept):
    row = "BOSE LTD,DEMB10002S,194C,02-May-2024,F,5000,100,100\n"
    t.call("POST", f"/files?kind=statement&filename={name}&made_on=2026-07-01", content=HEAD + row)
    assert t.call("GET", "")["files"][0]["source_file"] == kept


def test_unread_lines_need_a_yes(t):
    data = HEAD + "ASHA LTD,DEMA10001K,194C,02-May-2025,F,5000,100,100\nASHA LTD,DEMA10001K,194C,02-May-2025,F,5000,?,100\n"
    assert "line 3" in t.put_file("statement", "a.csv", data, 422)["detail"]
    t.call("POST", "/files?kind=statement&filename=a.csv&skip_unread=true&made_on=2026-07-01", content=data)
    t.put_file("statement", "a.zip", b"PK", 422)
    t.put_file("statement", "a.csv", b"", 422)


def test_a_formula_in_a_name_stays_text(t):
    t.put_file("books", "b.csv", "Date,Party Name,TDS Amount\n2025-05-02,=HYPERLINK(1),100\n")
    book = openpyxl.load_workbook(io.BytesIO(t.call("GET", "/report.xlsx")))
    cell = book["All sums"]["A2"]
    assert (cell.value, cell.data_type) == ("=HYPERLINK(1)", "s")


def test_who_may_see_and_change_it(t):
    t.call("POST", "/demo")
    viewer, stranger = t.dg.new_user("v@example.com"), t.dg.new_user("s@example.com")
    r = t.c.post(f"/api/dg/workspaces/{t.ws}/members", json={"email": "v@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 200, r.text
    got = t.call("GET", "", client=viewer)
    who = {"customer": got["parties"][0]["customer"], "year": got["parties"][0]["year"]}
    t.call("GET", "/letter", 403, viewer, params=who)
    t.call("POST", "/asked", 403, viewer, json={**who, "amount": 1, "letter_id": "tda_00000000"})
    t.call("DELETE", f"/files/{got['files'][0]['id']}", 403, viewer)
    t.put_file("statement", "a.csv", HEAD, 403, client=viewer)
    t.put_file("statement", "a.csv", HEAD, 403, step="/preview", client=viewer)
    assert t.c.get(f"/api/dg/workspaces/{t.ws}/cashflow/tds").status_code == 200
    assert stranger.get(f"/api/dg/workspaces/{t.ws}/cashflow/tds").status_code in (403, 404)
    assert stranger.get("/api/dg/tds/clients").json() == {"items": [], "closed": 0, "waiting": 0, "todo": [], "todo_count": 0}
    assert len(viewer.get("/api/dg/tds/clients").json()["items"]) == 1
    # A field of CashFlow that is hidden from viewers closes the page, and the workspace drops out of the client list.
    assert t.c.post(f"/api/dg/workspaces/{t.ws}/cashflow/demo/load", headers=H).status_code == 200
    r = t.c.put(f"/api/dg/workspaces/{t.ws}/ontology/types/{type_id_for(t.ws, 'sales_invoice')}/visibility",
                json={"property": "amount", "visible_to": "owner"}, headers=H)
    assert r.status_code == 200, r.text
    t.call("GET", "", 403, viewer)
    assert viewer.get("/api/dg/tds/clients").json() == {"items": [], "closed": 1, "waiting": 0, "todo": [], "todo_count": 0}


# ------------------------------------------------------------------ the list of all clients is kept, and never out of date
def _list(t, client=None):
    return (client or t.c).get("/api/dg/tds/clients").json()


def test_every_change_reaches_the_list_of_clients(t):
    t.call("POST", "/demo")

    def agrees(ask):
        fresh = t.call("GET", "")
        assert _list(t)["items"][0]["ask"] == fresh["totals"]["ask"] == ask
        with t.dg.rt.engine.connect() as conn:  # it is kept, so the next change has something to spoil
            assert tds_summary.kept(conn, [t.ws], date.today())[t.ws]["client"]["ask"] == ask
        return fresh
    got = agrees(195_000)
    t.call("PUT", "/deductors/DEMD10004D", json={"customer": "Deccan Buildtech"})
    agrees(125_000)
    t.call("DELETE", "/deductors/DEMD10004D")
    agrees(195_000)
    kaveri = next(p for p in got["parties"] if p["customer"].startswith("Kaveri"))
    who = {"customer": kaveri["customer"], "year": kaveri["year"]}
    letter = t.call("GET", "/letter", params=who)
    t.call("POST", "/asked", json={**who, "amount": letter["amount"], "letter_id": letter["letter_id"]})
    assert _list(t)["items"][0]["not_asked"] == 3
    day = date.today() - timedelta(days=500)
    old = {f["kind"]: f["id"] for f in got["files"] if f["year"] == tds.year_of(day)}
    t.call("POST", f"/files?kind=books&filename=b.csv&over={old.get('books', '')}", content=f"Date,Party Name,TDS Amount,Invoice No\n{day},Asha Ltd,900,A1\n")
    t.call("POST", f"/files?kind=statement&filename=s.csv&made_on={date.today()}", content=HEAD + f"BOSE,DEMB10002S,194C,{day},F,5000,7,7\n")
    agrees(900)
    # An invoice that was paid short by 10% of the amount before GST, imported on the CashFlow page.
    records = [{"record_type": "invoice", "external_id": "i1", "source_file": "i.csv", "attributes": {
                    "invoice_number": "S1", "customer": "Bose", "invoice_amount": 118_000, "invoice_date": day.isoformat(), "due_date": day.isoformat()}},
               {"record_type": "payment", "external_id": "p1", "source_file": "p.csv", "attributes": {
                    "payment_ref": "P1", "invoice_ref": "S1", "customer": "Bose", "payment_amount": 108_000, "payment_date": day.isoformat()}}]

    def imported():
        r = t.c.post(f"/api/dg/workspaces/{t.ws}/cashflow/records/import", json={"records": records}, headers=H)
        assert r.status_code == 200, r.text
    imported()
    agrees(10_900)
    records[1]["attributes"]["payment_amount"] = 118_000  # the same record, changed in place
    imported()
    agrees(900)
    books = next(f for f in t.call("GET", "")["files"] if f["kind"] == "books")
    t.call("DELETE", f"/files/{books['id']}")
    agrees(0)


def test_a_client_is_worked_out_again_when_a_day_changes_it():
    files = [_books("2025-05-02,Asha,100,A1", "2025-08-02,Bose,50,B1"), _statement("SOMEONE,DEMC10003N,194C,02-May-2025,F,10,1,1")]

    def look(today):
        got = tds.compare([], files, {}, today)
        for p in got["parties"]:
            p["next"], on = tds.next_step(p, "2026-07-10", (date(2026, 7, 11), p["ask"]) if p["ask"] else None, today)
            p["next_on"] = on.isoformat() if on else None
        return [(p["customer"], p["next"], p["fix_by"], p["ask"], p["early"]) for p in got["parties"]], min(tds.same_until(p, today) for p in got["parties"])
    today, turns = date(2025, 7, 1), []
    while today < date(2028, 6, 1):
        now, until = look(today)
        assert until >= today
        if until.year == 9999:
            break
        assert look(until)[0] == now, today
        today = until + timedelta(days=1)
        turns.append(today.isoformat())
    assert turns == ["2025-08-11", "2025-11-11", "2026-08-01", "2028-04-01"]


def test_a_change_while_a_client_is_worked_out(t, monkeypatch):
    t.call("POST", "/demo")
    real, threads = tds_summary.report, []

    def change():
        with t.dg.rt.engine.begin() as conn:
            forget_tds(conn, t.ws)
            conn.execute(T.tds_files.delete().where(T.tds_files.c.kind == "statement"))

    def slow(*args):
        got = real(*args)
        threads.append(threading.Thread(target=change))
        threads[0].start()
        threads[0].join(0.5)  # it has to wait until the older row is kept, and then drops it
        return got
    monkeypatch.setattr(tds_summary, "report", slow)
    assert tds_summary.summary(t.dg.rt.engine, t.ws, date.today())["client"]["ask"] == 195_000
    threads[0].join(10)
    monkeypatch.undo()
    assert _list(t)["items"][0]["ask"] == t.call("GET", "")["totals"]["ask"] == 0


def test_a_long_list_comes_in_parts(t, monkeypatch):
    for name in ("Client two", "Client three"):
        t.call("POST", "/demo")
        t.ws = t.dg.workspace(name)
    t.call("POST", "/demo")
    monkeypatch.setattr(tds_api, "PATIENCE", 0)
    seen = [(len(got["items"]), got["waiting"]) for got in (_list(t) for _ in range(4))]
    assert seen == [(1, 2), (2, 1), (3, 0), (3, 0)]


# ------------------------------------------------------------------ ledgers of many clients, and the letter
def test_a_ledger_finds_its_client(t):
    asha, foods = t.dg.workspace("Asha Pvt Ltd"), t.dg.workspace("Asha Foods LLP")
    table = "Date,Party Name,TDS Amount\n2025-05-02,Bose,100\n"

    def client(name, text=table, who=None):
        r = (who or t.c).post(f"/api/dg/tds/files/preview?kind=books&filename={name}", content=text, headers=H)
        assert r.status_code == 200, r.text
        return (r.json()["client"] or {}).get("id"), r.json()
    assert client("ledger.csv")[0] is None
    assert client("asha_tds.csv")[0] == asha
    assert client("TDS-ASHA-FOODS-2025.csv")[0] == foods
    assert client("Ashabai.csv")[0] is None
    got = client("asha_tds.csv", "ASHA FOODS LLP\nTDS Receivable\n" + table)
    assert got[0] == foods and got[1]["titles"] == ["ASHA FOODS LLP", "TDS Receivable"] and got[1]["lines"] == 1
    both = client("x.csv", "Asha Foods LLP\nAsha Pvt Ltd\n" + table)
    assert (both[0], both[1]["same_name"]) == (None, 2)
    assert client("asha_tds.csv", who=t.dg.new_user("s@example.com"))[0] is None
    t.dg.workspace("Asha Limited")
    assert (client("asha_tds.csv")[0], client("asha_tds.csv")[1]["same_name"]) == (None, 2)


def test_the_next_letter_knows_the_address_and_the_name(t):
    t.call("POST", "/demo")
    party = t.call("GET", "")["parties"][0]
    who = {"customer": party["customer"], "year": party["year"]}

    def letter():
        return t.call("GET", "/letter", params=who)

    def send(status=200, **more):
        got = letter()
        return t.call("POST", "/asked", status, json={**who, "amount": got["amount"], "letter_id": got["letter_id"], **more})
    assert (letter()["email"], letter()["signature"]) == ("", "") and letter()["message"].endswith("Thank you.\n\nFor Client one")
    for wrong in ("asha", "a@b", "a@example.com\nbcc:b@example.com", "a@example.com b@example.com", "a@example.com?bcc=b"):
        send(422, email=wrong)
    send(email="a@example.com , b@example.com", signature=" Asha Rao\nRao and Co ")
    assert (letter()["email"], letter()["signature"]) == ("a@example.com, b@example.com", "Asha Rao\nRao and Co")
    send()  # says nothing about them, so they stay
    assert letter()["email"] and letter()["signature"]
    with t.dg.rt.engine.connect() as conn:
        assert "a@example.com" not in str(conn.execute(T.audit_events.select()).all())
    send(email="", signature="")
    assert (letter()["email"], letter()["signature"]) == ("", "")
