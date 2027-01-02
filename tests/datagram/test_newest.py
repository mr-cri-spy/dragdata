"""The latest and the first record of a kind, what costs most, and "came from". All names and numbers are made up."""
from __future__ import annotations

import pytest

from .test_asked_numbers import Asker, table

BILLS = ("Invoices.csv", "Invoice No,Date,Client,Amount,Paid on", [
    ("INV-1", "2026-10-05", "Fern Hotels", 900, "2026-10-20"), ("INV-2", "2026-10-10", "Kora Clinics", 100, ""),
    ("INV-3", "2026-10-28", "Kora Clinics", 500, ""), ("INV-4", "2026-11-02", "First Flight", 300, "2026-11-09"), ("INV-5", "", "Fern Hotels", 70, "")])
WORK = ("Projects.csv", "Project Code,Project,Start,Budget (Rs.)", [("P-1", "Website", "2026-09-01", 250000), ("P-2", "App", "2026-08-15", 800000), ("P-3", "Portal", "2026-04-01", 120000)])
LEADS = ("Leads.csv", "Lead,Source,Stage", [("Anu", "Website", "Won"), ("Ben", "Referral", "Won"), ("Cara", "Website", "Lost")])


@pytest.fixture
def w(dg):
    ws = dg.workspace()
    dg.upload(ws, [table(*f) for f in (BILLS, WORK, LEADS)])
    return Asker(dg, ws)


@pytest.mark.parametrize("question, day, which", [
    ("latest invoice", "2026-11-02", "INV-4"), ("When was the last invoice to Kora?", "2026-10-28", "INV-3"), ("oldest unpaid invoice", "2026-10-10", "INV-2"),
    ("most recent invoice of Kora Clinics", "2026-10-28", "INV-3"), ("first invoice", "2026-10-05", "INV-1"), ("latest invoice in October 2026", "2026-10-28", "INV-3"),
    ("first project", "2026-04-01", "P-3")])
def test_the_latest_or_first_one(w, question, day, which):
    got = w.ask(question)
    assert got["answer"].startswith(f"{day}: {which}."), got["answer"]
    assert len(got["nodes"]) == 1


def test_what_has_no_date_is_said_and_all_of_one_day_are_named(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Visits.csv", "Visit No,Date,Site", [("V-1", "2026-10-05", "Pune"), ("V-2", "2026-10-05", "Surat"), ("V-3", "2026-10-01", "Pune"), ("V-4", "", "Pune")])])
    got = Asker(dg, ws).ask("latest visit")
    assert "V-1" in got["answer"] and "V-2" in got["answer"] and "V-3" not in got["answer"] and len(got["nodes"]) == 2
    assert "1 were left out because their date is missing" in got["answer"]


@pytest.mark.parametrize("question", ["invoices of First Flight", "latest invoice of Zeta", "last name", "who sent the last invoice"])
def test_first_and_last_can_be_something_else(w, question):
    assert "Read as: Latest" not in (said := w.ask(question)["answer"]) and "Read as: Earliest" not in said


def test_two_dates_are_asked_back(w):
    assert "paid on or another date" in w.ask("last paid invoice")["answer"]


def test_last_week_stays_a_time(w):
    assert not w.ask("invoices last week").get("worked_out")


def test_what_costs_most(w):
    assert w.groups("most expensive project")[0] == ("P-2", 800000)
    assert w.groups("which is the cheapest project")[0] == ("P-3", 120000)


def test_the_price_of_an_item_is_not_added_up(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Order lines.csv", "Order No,Item,Price", [("S/1", "Wire", 100), ("S/2", "Wire", 100), ("S/3", "Bulb", 150)])])
    assert Asker(dg, ws).groups("most expensive item")[0] == ("Bulb", 150)


def test_where_leads_came_from(w):
    assert w.value("how many leads came from referral") == 1
