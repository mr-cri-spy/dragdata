"""TDS recovery: which tax that customers kept back is missing in the statement, whom to ask, and by when."""
from __future__ import annotations

import csv
import io
from datetime import date

import openpyxl
import pytest

from dragdata.datagram import tds
from dragdata.datagram.extract import ExtractionError
from dragdata.datagram.pipeline import type_id_for
from dragdata.datagram.tds_files import read_books, read_statement

from .conftest import H

TODAY = date(2026, 12, 24)
HEAD = "Name of Deductor,TAN of Deductor,Section,Transaction Date,Status of Booking,Amount Paid / Credited(Rs.),Tax Deducted(Rs.),TDS Deposited(Rs.)\n"


def _statement(*rows, made="2026-07-10", year="2025-26"):
    got = read_statement("26as.csv", (HEAD + "\n".join(rows)).encode())
    assert not got.unread, got.unread
    return {"kind": "statement", "year": year, "made_on": made, "lines": got.lines}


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


@pytest.mark.parametrize("name,data,word", [("26as.zip", b"PK", "zip"), ("26as.pdf", b"%PDF", "PDF"), ("x.csv", b"a,b\n1,2\n", "No table"),
                                            ("x.xlsx", b"nothing", "Office"), ("x.txt", b"a\x00b", "")])
def test_files_that_are_refused(name, data, word):
    with pytest.raises(ExtractionError) as e:
        read_statement(name, data)
    assert word in e.value.message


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
    old = {"kind": "statement", "year": "2026-27", "made_on": "2026-07-20", "lines": []}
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
    files = [{"kind": "statement", "year": "2025-26", "made_on": "2026-07-10", "lines": read_statement("s.txt", statement).lines},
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


# ------------------------------------------------------------------ the API
class Tax:
    def __init__(self, dg):
        self.dg, self.c, self.ws = dg, dg.client, dg.workspace("Client one")

    def call(self, method, path, status=200, client=None, **kw):
        r = (client or self.c).request(method, f"/api/dg/workspaces/{self.ws}/cashflow/tds{path}", headers=H, **kw)
        assert r.status_code == status, r.text
        return r.json() if "json" in r.headers.get("content-type", "") else r.text

    def put_file(self, kind, name, data, status=200, step="", **kw):
        return self.call("POST", f"/files{step}?kind={kind}&filename={name}", status, content=data, **kw)


@pytest.fixture
def t(dg):
    return Tax(dg)


def test_from_files_to_a_letter(t):
    t.call("POST", "/demo")
    t.call("POST", "/demo", 409)
    got = t.call("GET", "")
    assert got["totals"]["ask"] == 195_000 and len(got["files"]) == 2 and got["invoices"] == 8
    party = next(p for p in got["parties"] if p["customer"].startswith("Kaveri"))
    who = {"customer": party["customer"], "year": party["year"]}
    assert "TD-103" in t.call("GET", "/letter", params=who)["message"]
    t.call("POST", "/asked", json=who)
    party = next(p for p in t.call("GET", "")["parties"] if p["customer"].startswith("Kaveri"))
    assert party["asked"][0]["amount"] == 60_000 and party["asked"][0]["by"] == "Admin"
    t.call("PUT", "/deductors/DEMD10004D", json={"customer": "Deccan Buildtech"})
    t.call("PUT", "/deductors/DEMZ99999Z", 404, json={"customer": "Deccan Buildtech"})
    assert t.call("GET", "")["totals"]["ask"] == 125_000
    t.call("GET", "/letter", 409, params={"customer": "Deccan Buildtech", "year": party["year"]})
    t.call("DELETE", "/deductors/DEMD10004D")
    t.call("DELETE", "/deductors/DEMD10004D", 404)
    rows = list(csv.DictReader(io.StringIO(t.call("GET", "/report.csv"))))
    assert sum(float(r["TDS"]) for r in rows if r["Result"] in ("Not reported", "Reported, not final")) == 195_000
    mine = t.c.get("/api/dg/tds/clients").json()
    assert mine["closed"] == 0 and [(c["name"], c["ask"], c["customers"], c["not_asked"], c["example"]) for c in mine["items"]] == [("Client one", 195_000, 4, 3, True)]


def test_a_newer_statement_takes_the_place_of_the_old_one(t):
    row = "ASHA LTD,DEMA10001K,194C,02-May-2025,F,5000,100,100\n"
    first = t.put_file("statement", "a.csv", HEAD + row, step="/preview")
    assert (first["lines"], first["tds"], first["years"], first["replaces"]) == (1, 100, ["2025-26"], []) and not t.call("GET", "")["files"]
    t.put_file("statement", "a.csv", HEAD + row)
    two = HEAD + row + row.replace("100,100", "50,50")
    assert t.put_file("statement", "b.csv", two, step="/preview")["replaces"][0]["source_file"] == "a.csv"
    t.put_file("statement", "b.csv", two)
    files = t.call("GET", "")["files"]
    assert [(f["source_file"], f["lines"], f["tds"]) for f in files] == [("b.csv", 2, 150)]
    t.call("DELETE", f"/files/{files[0]['id']}")
    t.call("DELETE", f"/files/{files[0]['id']}", 404)


def test_unread_lines_need_a_yes(t):
    data = HEAD + "ASHA LTD,DEMA10001K,194C,02-May-2025,F,5000,100,100\nASHA LTD,DEMA10001K,194C,02-May-2025,F,5000,?,100\n"
    assert "line 3" in t.put_file("statement", "a.csv", data, 422)["detail"]
    t.call("POST", "/files?kind=statement&filename=a.csv&skip_unread=true", content=data)
    t.put_file("statement", "a.zip", b"PK", 422)
    t.put_file("statement", "a.csv", b"", 422)


def test_a_formula_in_a_name_stays_text(t):
    t.put_file("books", "b.csv", "Date,Party Name,TDS Amount\n2025-05-02,=HYPERLINK(1),100\n")
    assert "'=HYPERLINK(1)" in t.call("GET", "/report.csv")


def test_who_may_see_and_change_it(t):
    t.call("POST", "/demo")
    viewer, stranger = t.dg.new_user("v@example.com"), t.dg.new_user("s@example.com")
    r = t.c.post(f"/api/dg/workspaces/{t.ws}/members", json={"email": "v@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 200, r.text
    got = t.call("GET", "", client=viewer)
    who = {"customer": got["parties"][0]["customer"], "year": got["parties"][0]["year"]}
    t.call("GET", "/letter", 403, viewer, params=who)
    t.call("POST", "/asked", 403, viewer, json=who)
    t.call("DELETE", f"/files/{got['files'][0]['id']}", 403, viewer)
    t.put_file("statement", "a.csv", HEAD, 403, client=viewer)
    t.put_file("statement", "a.csv", HEAD, 403, step="/preview", client=viewer)
    assert t.c.get(f"/api/dg/workspaces/{t.ws}/cashflow/tds").status_code == 200
    assert stranger.get(f"/api/dg/workspaces/{t.ws}/cashflow/tds").status_code in (403, 404)
    assert stranger.get("/api/dg/tds/clients").json() == {"items": [], "closed": 0}
    assert len(viewer.get("/api/dg/tds/clients").json()["items"]) == 1
    # A field of CashFlow that is hidden from viewers closes the page, and the workspace drops out of the client list.
    r = t.c.put(f"/api/dg/workspaces/{t.ws}/ontology/types/{type_id_for(t.ws, 'sales_invoice')}/visibility",
                json={"property": "amount", "visible_to": "owner"}, headers=H)
    assert r.status_code == 200, r.text
    t.call("GET", "", 403, viewer)
    assert viewer.get("/api/dg/tds/clients").json() == {"items": [], "closed": 1}
