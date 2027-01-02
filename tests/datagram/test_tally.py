"""Tally read directly, from a stand-in that answers in the shapes that its makers document. Not from a real Tally."""
from __future__ import annotations

import re
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from pydantic import ValidationError

from dragdata.datagram import sources as S
from dragdata.datagram import tally as Y
from dragdata.datagram import tally_xml as X

from .conftest import H

KINDS = {"Sales": "Sales", "GST Invoice": "Sales", "Export Invoice": "GST Invoice", "Sales Order": "Sales Order", "Receipt": "Receipt",
         "Receipt Note": "Receipt Note", "Counter Cash": "Receipt", "Credit Note": "Credit Note"}


def voucher(n, day, kind="Sales", amount="100.00", party="Asha & Sons", more="", attrs=""):
    return (day, f'<TALLYMESSAGE xmlns:UDF="TallyUDF"><VOUCHER REMOTEID="guid-{n}" VCHTYPE="{kind}" ACTION="Create" {attrs}>'
                 f"<DATE>{day:%Y%m%d}</DATE><VOUCHERTYPENAME>{kind}</VOUCHERTYPENAME><VOUCHERNUMBER>{n}</VOUCHERNUMBER>"
                 f"<PARTYLEDGERNAME>{party.replace('&', '&amp;')}</PARTYLEDGERNAME>{more}"
                 f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{party.replace('&', '&amp;')}</LEDGERNAME><ISPARTYLEDGER>Yes</ISPARTYLEDGER>"
                 f"<AMOUNT>-{amount}</AMOUNT></ALLLEDGERENTRIES.LIST></VOUCHER></TALLYMESSAGE>")


class StandIn:
    def __init__(self):
        self.vouchers, self.asked, self.answer, self.ignores_days = [], [], None, False
        self.companies = ["Asha & Sons Traders", "Second Books"]
        self.ledgers = ""
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                asked = self.rfile.read(int(self.headers["content-length"])).decode()
                outer.asked.append(asked)
                body = outer.reply(asked) if outer.answer is None else outer.answer
                self.send_response(200)
                self.send_header("content-type", "text/xml;charset=utf-8")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reply(self, asked):
        name = re.search("<ID>(.*?)</ID>", asked)[1]
        if name == "DayBook":
            a, b = (_date(re.search(rf'<{t} TYPE="Date">(.*?)</{t}>', asked)[1]) for t in ("SVFROMDATE", "SVTODATE"))
            inside = "".join(x for d, x in self.vouchers if self.ignores_days or a <= d <= b)
        elif name == "DataGram Company":
            inside = "<CMPINFO><COMPANY>0</COMPANY></CMPINFO>" + "".join(f'<COMPANY NAME="{c.replace("&", "&amp;")}"/>' for c in self.companies)
        elif name == "DataGram VoucherType":
            inside = "".join(f'<VOUCHERTYPE NAME="{k}"><PARENT TYPE="String">{p}</PARENT></VOUCHERTYPE>' for k, p in KINDS.items())
        else:
            inside = self.ledgers
        return f"<ENVELOPE><HEADER><VERSION>1</VERSION><STATUS>1</STATUS></HEADER><BODY><DATA>{inside}</DATA></BODY></ENVELOPE>".encode()


def _date(said):
    d, m, y = said.split("-")
    return date(int(y), Y._MONTHS.index(m) + 1, int(d))


@pytest.fixture
def books():
    b = StandIn()
    yield b
    b.server.shutdown()
    b.server.server_close()


@pytest.fixture
def on(dg_with):
    return dg_with(tally=True)


def asks(books, **kw):
    return S.Tally(**{"kind": "tally", "port": books.port, "company": "Asha & Sons Traders", "since": TODAY - timedelta(days=70), **kw})


def rows(books, settings, **kw):
    c = asks(books, **kw)
    lines = Y._rows(c, settings)
    return [dict(zip(Y.COLUMNS[c.what], r)) for r in lines], c


TODAY = date.today()


def test_sales_of_every_month_with_the_kinds_that_the_company_named_itself(on, books):
    old = TODAY - timedelta(days=60)
    books.vouchers = [voucher("S1", old), voucher("S2", TODAY, "GST Invoice", "1,250.50"), voucher("S3", TODAY, "Export Invoice"),
                      voucher("O1", TODAY, "Sales Order"), voucher("C1", TODAY, "Credit Note"), voucher("N1", TODAY, "Receipt Note")]
    got, c = rows(books, on.settings)
    assert [(r["Invoice Number"], r["Invoice Amount"], r["Invoice Date"]) for r in got] == [
        ("S1", "100.00", old.isoformat()), ("S2", "1250.50", TODAY.isoformat()), ("S3", "100.00", TODAY.isoformat())]
    assert got[0]["Customer"] == "Asha & Sons" and got[0]["Tally Voucher ID"] == "guid-S1" and c._left == 0
    assert [r["Order Reference"] for r in rows(books, on.settings, what="orders")[0]] == ["O1"]
    days = [a for a in books.asked if "DayBook" in a]
    assert len(days) >= 6 and all("<SVCURRENTCOMPANY>Asha &amp; Sons Traders</SVCURRENTCOMPANY>" in a for a in days)
    assert all("<TALLYREQUEST>Export</TALLYREQUEST>" in a and "Import" not in a for a in books.asked)


def test_what_is_not_in_the_books_is_left_out_and_what_cannot_be_read_is_told(on, books):
    books.vouchers = [voucher("S1", TODAY), voucher("S2", TODAY, more="<ISOPTIONAL>Yes</ISOPTIONAL>"),
                      voucher("S3", TODAY, more="<ISCANCELLED>Yes</ISCANCELLED>"), voucher("S4", TODAY, amount="0")]
    got, c = rows(books, on.settings)
    assert [r["Invoice Number"] for r in got] == ["S1"] and c._left == 1


def test_receipts_and_not_goods_that_came_in(on, books):
    books.vouchers = [voucher("R1", TODAY, "Counter Cash", "70"), voucher("N1", TODAY, "Receipt Note")]
    assert [(r["Payment Reference"], r["Payment Amount"]) for r in rows(books, on.settings, what="receipts")[0]] == [("R1", "70.00")]
    assert X._voucher_rows([X.ET.fromstring(voucher("N1", TODAY, "Receipt Note")[1])[0]], 9)[2] == []


def entry(name, amount, debit, more=""):
    return (f"<ALLLEDGERENTRIES.LIST><LEDGERNAME>{name}</LEDGERNAME>{debit and f'<ISDEEMEDPOSITIVE>{debit}</ISDEEMEDPOSITIVE>'}"
            f"<ISPARTYLEDGER>Yes</ISPARTYLEDGER><AMOUNT>{amount}</AMOUNT>{more}</ALLLEDGERENTRIES.LIST>")


@pytest.mark.parametrize("no, yes", [("No", "Yes"), ("", "")])
def test_the_bank_is_no_customer_also_where_tally_marks_it_as_a_party(no, yes):
    def paid(*entries):
        v = X.ET.fromstring('<VOUCHER REMOTEID="r1" VCHTYPE="Receipt"><DATE>20261212</DATE><VOUCHERNUMBER>R1</VOUCHERNUMBER>'
                            f"<PARTYLEDGERNAME>HDFC Bank</PARTYLEDGERNAME>{''.join(entries)}</VOUCHER>")
        return [(r["Payment ID"], r["Customer"], r["Payment Amount"], r["Invoice Reference"]) for r in X._voucher_rows([v], 9)[2]]
    bill = "<BILLALLOCATIONS.LIST><NAME>S1</NAME><AMOUNT>600</AMOUNT></BILLALLOCATIONS.LIST>"
    assert paid(entry("Asha", "1000", no), entry("HDFC Bank", "-1000", yes)) == [("r1", "Asha", "1000.00", "")]
    assert paid(entry("HDFC Bank", "-1500", yes), entry("Asha", "1000", no, bill), entry("Bharat", "500", no)) == [
        ("r1:1", "Asha", "600.00", "S1"), ("r1:unallocated", "Asha", "400.00", ""), ("r1:customer:2", "Bharat", "500.00", "")]


def test_rows_that_are_too_large_for_a_file_are_not_kept(on, books, dg_with):
    books.vouchers = [voucher(f"S{i}", TODAY - timedelta(days=i), party="A" * 90) for i in range(40)]
    c = asks(books)
    assert len(S.read(c, "", on.settings)[0]) > 3000
    with pytest.raises(S.SourceError, match="too large for one file"):
        S.read(c, "", dg_with(tally=True, max_file_bytes=3000).settings)


def test_ledgers_say_the_side_of_their_balance_and_another_currency_is_not_zero(on, books):
    def one(name, balance):
        return (f'<LEDGER NAME="{name}"><PARENT>&#4; Sundry Debtors</PARENT><CLOSINGBALANCE>{balance}</CLOSINGBALANCE>'
                f"<UDF:NOTE>x</UDF:NOTE><GUID>g-{name}</GUID></LEDGER>")
    books.ledgers = one("Asha", "-1200.5") + one("Bharat", "300") + one("Cash", "") + one("Dubai", "$ 5 @ 80")
    got, _ = rows(books, on.settings, what="ledgers")
    assert [(r["Ledger"], r["Closing Balance"], r["Balance Side"]) for r in got] == [
        ("Asha", "1200.50", "Debit"), ("Bharat", "300.00", "Credit"), ("Cash", "0.00", ""), ("Dubai", "", "")]
    assert got[0]["Group"] == "Sundry Debtors" and got[0]["Tally Ledger ID"] == "g-Asha"


def test_a_company_that_is_not_open_and_days_that_were_not_asked_for_stop_it(on, books):
    with pytest.raises(S.SourceError, match="not open in Tally. Open now: Asha"):
        rows(books, on.settings, company="Other")
    books.vouchers, books.ignores_days = [voucher("S1", TODAY - timedelta(days=400))], True
    with pytest.raises(S.SourceError, match="cannot be trusted"):
        rows(books, on.settings)


@pytest.mark.parametrize("answer, says", [
    (b"<ENVELOPE><BODY><DATA><LINEERROR>Could not find Report</LINEERROR></DATA></BODY></ENVELOPE>", "Tally refused: Could not find Report"),
    (b"<ENVELOPE><HEADER><STATUS>0</STATUS></HEADER></ENVELOPE>", "Tally refused"),
    (b"<html><body>hello</body></html>", "does not answer like Tally"),
    (b"<ENVELOPE><BODY>", "could not be read as XML"),
    (b'<!DOCTYPE a [<!ENTITY b "c">]><ENVELOPE>&b;</ENVELOPE>', "could not be read as XML")])
def test_answers_that_are_no_data_are_told(on, books, answer, says):
    books.answer = answer
    with pytest.raises(S.SourceError, match=says):
        rows(books, on.settings)


def test_a_long_answer_is_asked_for_in_smaller_parts(on, books, dg_with):
    books.vouchers = [voucher(f"S{i}", TODAY.replace(day=1) - timedelta(days=i), more=f"<NARRATION>{'x' * 900}</NARRATION>") for i in range(1, 11)]
    small = dg_with(tally=True, max_file_bytes=3000).settings
    got, _ = rows(books, small)
    assert sorted(r["Invoice Number"] for r in got) == sorted(f"S{i}" for i in range(1, 11))
    books.vouchers = [voucher("S1", TODAY, more=f"<NARRATION>{'x' * 9000}</NARRATION>")]
    with pytest.raises(S.SourceError, match="alone is too long"):
        rows(books, small)


def test_tally_that_is_closed(on, books):
    books.server.shutdown()
    books.server.server_close()
    with pytest.raises(S.SourceError, match="Nothing answers on port"):
        rows(books, on.settings)


def test_an_owner_looks_adds_it_and_it_is_pulled(on, books):
    ws = on.workspace()
    base = f"/api/dg/workspaces/{ws}/sources"
    config = asks(books).model_dump(mode="json")

    def call(path, body):
        return on.client.post(base + path, json=body, headers=H)
    assert on.client.get(base).json()["tally"] is True
    assert call("/look", {"config": {**config, "company": ""}}).json() == {"companies": books.companies}
    books.vouchers = [voucher("S1", TODAY), voucher("S0", TODAY, amount="0")]
    seen = call("/look", {"config": config}).json()
    assert seen["columns"] == Y.COLUMNS["sales"] and seen["rows"][0][0] == "S1"
    assert call("", {"name": "Invoices", "config": {**config, "company": ""}}).status_code == 422
    sid = call("", {"name": "Invoices", "config": config}).json()["id"]
    assert S.pull_one(on.rt.engine, on.rt.store, on.settings) == sid
    run = on.client.get(base).json()["items"][0]["runs"][0]
    assert (run["status"], run["rows"]) == ("loaded", 1) and "1 voucher without a readable number or amount left out" in run["message"]
    on.drain()
    assert "S1" in on.client.get(f"/api/dg/workspaces/{ws}/graph").text


def test_a_tally_that_is_closed_for_days_keeps_its_schedule(on, books):
    ws = on.workspace()
    base = f"/api/dg/workspaces/{ws}/sources"
    body = {"name": "Invoices", "every": "day", "config": asks(books).model_dump(mode="json")}
    sid = on.client.post(base, json=body, headers=H).json()["id"]
    books.companies = []
    for _ in range(S.STOP_AFTER_FAILURES + 1):
        with on.rt.engine.begin() as conn:
            conn.execute(S.T.data_sources.update().values(next_run_at=S.T.now()))
        assert S.pull_one(on.rt.engine, on.rt.store, on.settings) == sid
    one = on.client.get(base).json()["items"][0]
    assert (one["every"], one["stopped"], one["runs"][0]["message"]) == (
        "day", False, "The company 'Asha & Sons Traders' is not open in Tally. No company is open")


def test_a_server_that_others_reach_refuses_it(dg, books):
    ws = dg.workspace()
    base = f"/api/dg/workspaces/{ws}/sources"
    body = {"name": "Invoices", "config": asks(books).model_dump(mode="json")}
    assert dg.client.get(base).json()["tally"] is False
    for path in ("/look", ""):
        r = dg.client.post(base + path, json=body, headers=H)
        assert r.status_code == 422 and "only be read by the DataGram program" in r.text
    with pytest.raises(S.SourceError, match="only be read by"):
        S.read(asks(books), "", dg.settings)
    assert books.asked == []


def test_only_the_port_can_be_chosen(books):
    for wrong in ({"port": 80}, {"host": "10.0.0.1"}, {"company": "a\nb"}, {"what": "payments"}):
        with pytest.raises(ValidationError):
            asks(books, **wrong)


def test_months_join_without_a_gap():
    assert Y._months(date(2026, 11, 20), date(2027, 1, 5)) == [(date(2026, 11, 20), date(2026, 11, 30)), (date(2026, 12, 1), date(2026, 12, 31)),
                                                              (date(2027, 1, 1), date(2027, 1, 5))]
