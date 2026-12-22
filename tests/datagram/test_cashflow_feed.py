"""Scheduled pulls that keep CashFlow up to date, and the checks that run as days pass."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import cashflow_feed as F
from dragdata.datagram import db as T
from dragdata.datagram.cashflow import _day, amount

from .test_sources import Work

PAST, AHEAD = (date.today() + timedelta(days=d) for d in (-40, 40))
HEAD = "Invoice No,Buyer,Total,Paid,Due"
INVOICES = {"record_type": "invoice", "mapping": {
    "invoice_number": "Invoice No", "customer": "Buyer", "invoice_amount": "Total", "paid_amount": "Paid", "due_date": "Due"}}


def sheet(*rows: str) -> bytes:
    return "\n".join([HEAD, *rows, ""]).encode()


A = f'A-1,Meridian,"4,85,000",0,{PAST:%d/%m/%Y}'
B = f"A-2,Northstar,₹90000,0,{AHEAD:%d/%m/%Y}"
C = f"A-3,Orion,70000,20000,{PAST:%d/%m/%Y}"


class Feeds(Work):
    def connected(self, *rows, **kw):
        sid = self.add(**kw)
        self.pull(sheet(*rows))
        self.message = self.call("PUT", f"sources/{sid}/cashflow", INVOICES)["message"]
        return sid

    def cases(self, status="active"):
        return {(c["kind"], c["reference"]): c for c in self.call("GET", f"cashflow/exceptions?status={status}")["items"]}

    def records(self):
        with self.dg.rt.engine.connect() as conn:
            return {r.external_id: r for r in conn.execute(sa.select(T.cashflow_records).where(T.cashflow_records.c.workspace_id == self.ws))}


@pytest.fixture
def w(dg):
    return Feeds(dg)


def test_each_pull_brings_cashflow_up_to_date(w):
    sid = w.connected(A, B, C)
    assert w.message == "CashFlow records: 3 new, 0 changed, 0 removed. Cases: 2 opened, 0 cleared"
    found = w.cases()
    assert set(found) == {("overdue_invoice", "A-1"), ("short_payment", "A-3")}
    assert found["overdue_invoice", "A-1"]["exposure"] == 485000
    evidence = found["overdue_invoice", "A-1"]["evidence"][0]
    assert evidence["source_file"] == "Invoices.csv" and evidence["source_location"]["line"] == 2
    # A-1 is paid, A-3 has left the source, A-4 is new.
    run = w.again(sid, sheet(A.replace(",0,", ",485000,"), B, f"A-4,Veda,1000,0,{PAST:%d/%m/%Y}"))
    assert run["status"] == "loaded" and run["message"] == "CashFlow records: 1 new, 1 changed, 1 removed. Cases: 1 opened, 2 cleared"
    assert set(w.cases()) == {("overdue_invoice", "A-4")} and set(w.records()) == {f"Invoices.csv:A-{n}" for n in (1, 2, 4)}
    nodes = {n["title"] for n in w.call("GET", "graph?limit=500")["nodes"]}
    assert "A-4" in nodes and "A-3" not in nodes and "Orion" not in nodes  # only the row that left spoke of them


def test_the_same_file_changes_nothing(w):
    sid = w.connected(A)
    before = w.records()
    run = w.again(sid, sheet(A))
    assert (run["status"], run["message"]) == ("unchanged", "Nothing has changed since the last pull. CashFlow: no change")
    assert w.records() == before


def test_a_failed_update_is_said_and_tried_again(w, monkeypatch):
    sid = w.connected(A)
    with monkeypatch.context() as m:
        m.setattr(F, "replace", lambda *a: 1 / 0)
        run = w.again(sid, sheet(A, B))
    assert "CashFlow could not be updated" in run["message"] and len(w.records()) == 1
    assert "1 new" in w.again(sid, sheet(A, B))["message"] and len(w.records()) == 2


def test_rows_that_cannot_be_read_are_left_out_and_counted(w):
    sid = w.connected(A, B, C)
    run = w.again(sid, sheet(A, B, "A-5,Veda,soon,0,", ",Veda,10,0,", "A-6,Veda,10,0,next week"))
    assert "Left out: " in run["message"]
    for why in ("1 with unreadable invoice amount", "1 with no invoice number", "1 with unreadable due date"):
        assert why in run["message"]
    assert set(w.records()) == {"Invoices.csv:A-1", "Invoices.csv:A-2"}


def test_a_pull_cashflow_can_hardly_use_is_held(w):
    sid = w.connected(A, B, C)
    bad = sheet(A, "A-2,N,x,0,", "A-3,O,x,0,")
    run = w.again(sid, bad)
    assert run["status"] == "held" and "CashFlow could use 1 rows, after 3 last time" in run["message"]
    assert len(w.records()) == 3
    assert w.again(sid, bad, accept_changes=True)["status"] == "loaded" and len(w.records()) == 1
    assert w.again(sid, sheet("A-1,M,x,0,"), accept_changes=True)["status"] == "held"  # nothing at all is never loaded


def test_an_invoice_number_used_twice_is_a_case_not_an_error(w):
    w.connected(A, A.replace("Meridian", "Meridian Ltd"))
    assert set(w.cases()) == {("duplicate_invoice", "A-1")}
    assert set(w.records()) == {"Invoices.csv:A-1", "Invoices.csv:A-1#2"}


def test_only_its_own_records_are_removed(w):
    byhand = {"record_type": "invoice", "external_id": "H-1", "source_file": "hand.csv",
              "attributes": {"invoice_number": "H-1", "invoice_amount": 5}}
    w.call("POST", "cashflow/records/import", {"records": [byhand]})
    sid = w.connected(A, B)
    assert w.call("POST", f"sources/{sid}/cashflow/preview", INVOICES) == {"total": 2, "ready": 2, "skipped": [], "others": 1}
    w.again(sid, sheet(B, C))
    assert "H-1" in w.records()
    assert w.call("GET", "sources")["items"][0]["cashflow"]["record_type"] == "invoice"
    w.call("DELETE", f"sources/{sid}/cashflow?remove_records=true")
    assert set(w.records()) == {"H-1"} and w.source(sid)["cashflow"] is None
    assert w.again(sid, sheet(A, B))["message"] == "" and set(w.records()) == {"H-1"}


def test_stopping_or_deleting_keeps_the_records(w):
    sid = w.connected(A, B)
    w.call("DELETE", f"sources/{sid}/cashflow")
    assert len(w.records()) == 2
    w.call("PUT", f"sources/{sid}/cashflow", INVOICES)
    w.call("DELETE", f"sources/{sid}")
    assert len(w.records()) == 2


def test_who_may_connect_and_what_is_refused(w):
    sid = w.add()
    assert "Pull this source once first" in w.call("GET", f"sources/{sid}/cashflow", expect=422)["detail"]
    w.pull(sheet(A))
    assert w.call("GET", f"sources/{sid}/cashflow")["columns"] == HEAD.split(",")
    path = f"sources/{sid}/cashflow"
    w.call("PUT", path, {"record_type": "invoice", "mapping": {"invoice_number": "Invoice No"}}, expect=422)  # no amount
    w.call("PUT", path, {"record_type": "invoice", "mapping": {**INVOICES["mapping"], "secret": "Due"}}, expect=422)
    w.call("PUT", path, {"record_type": "invoice", "mapping": {**INVOICES["mapping"], "due_date": "Gone"}}, expect=422)
    w.call("PUT", path, {"record_type": "payment", "mapping": {"external_id": "Buyer", "payment_amount": "Due"}}, expect=422)
    assert not w.records()
    other = Feeds(w.dg)
    other.call("PUT", path, INVOICES, expect=404)
    w.dg.new_user("ed@example.com")
    w.call("POST", "members", {"email": "ed@example.com", "role": "editor"})
    editor = w.dg.login("ed@example.com", client=type(w.dg.client)(w.dg.app))
    for method, at, body in (("GET", path, None), ("POST", f"{path}/preview", INVOICES), ("PUT", path, INVOICES), ("DELETE", path, None)):
        w.call(method, at, body, 403, editor)


def test_a_row_that_only_moves_is_not_a_changed_record(w):
    sid = w.connected(B, C)
    run = w.again(sid, sheet(A, B, C))
    assert run["message"].startswith("CashFlow records: 1 new, 0 changed, 0 removed.")
    assert w.records()["Invoices.csv:A-2"].attributes["_source_location"]["line"] == 3


def test_an_invoice_falls_overdue_without_a_new_file(w, monkeypatch):
    w.connected(B)
    engine = w.dg.rt.engine
    assert not w.cases()
    while F.check_day(engine):
        pass
    assert not w.cases()

    class Later(date):
        @classmethod
        def today(cls):
            return AHEAD + timedelta(days=1)
    monkeypatch.setattr("dragdata.datagram.cashflow_checks.date", Later)
    assert F.check_day(engine) is None  # once a day is enough
    assert F.check_day(engine, Later.today().isoformat()) == w.ws
    assert set(w.cases()) == {("overdue_invoice", "A-2")}
    assert "A-2" in {n["title"] for n in w.call("GET", "graph?limit=500")["nodes"]}


@pytest.mark.parametrize("texts, days", [
    (["03/04/2026", "25/12/2026"], ["2026-04-03", "2026-12-25"]),
    (["03/04/2026", "12/25/2026"], ["2026-03-04", "2026-12-25"]),  # the column can only be month first
    (["2026-12-25 10:00:00+00", "2026-01-02"], ["2026-12-25", "2026-01-02"]),
    (["25-Dec-2026", "soon"], ["2026-12-25", None])])
def test_a_column_of_dates_is_read_one_way(texts, days):
    assert [F._dates(texts)[t] for t in texts] == days


def test_amounts_and_dates_as_people_write_them():
    assert [amount(x) for x in ("4,85,000.50", "₹ 1,000", "Rs. 20", "(500)", "INR 7", 3.5)] == [
        amount(x) for x in ("485000.50", "1000", "20", "-500", "7", "3.5")]
    assert amount("soon") is None and amount("") is None and amount("nan") is None and amount(True) is None
    assert _day("25/12/2026") == _day("25-Dec-2026") == _day("2026-12-25T09:00:00") == date(2026, 12, 25)
