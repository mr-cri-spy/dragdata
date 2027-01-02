"""Questions about how a record stands: unpaid, open, billable. All names and numbers are made up."""
from __future__ import annotations

import pytest

from .test_asked_numbers import Asker, H, table


@pytest.fixture
def w(dg):
    ws = dg.workspace()
    dg.upload(ws, [
        table("Invoices.csv", "Invoice No,Date,Client,Amount,Paid on",
              [("I/1", "2026-10-05", "Blue Fern", 100, "2026-10-20"), ("I/2", "2026-10-10", "Kora", 200, ""), ("I/3", "2026-10-28", "Kora", 150, "")]),
        table("Tickets.csv", "Ticket,Opened,Closed,Priority", [(101, "2026-10-01", "2026-10-02", "High"), (102, "2026-10-03", "", "Low"), (103, "2026-10-04", "2026-10-04", "High")]),
        table("Timesheet.csv", "Date,Employee,Hours,Billable",
              [("2026-10-01", "Ravi", 6, "Yes"), ("2026-10-02", "Ravi", 4, "No"), ("2026-10-02", "Sana", 8, "Yes"), ("2026-10-03", "Sana", 7, "Yes")]),
        table("Projects.csv", "Project Code,Title,Budget (Rs.)", [("P-1", "Website", "2.5 lakh"), ("P-2", "App", "8 lakh")])])
    return Asker(dg, ws)


@pytest.mark.parametrize("question, value, reading", [
    ("total of unpaid invoices", 350, "paid on is empty"), ("total amount of invoices not paid yet", 350, "paid on is empty"),
    ("how many invoices are paid", 1, "paid on is filled in"), ("how many tickets are open", 1, "closed is empty"),
    ("how many high tickets are closed", 2, "priority is High and closed is filled in"), ("total billable hours", 21, "billable is yes"),
    ("total non-billable hours", 4, "billable is no"), ("highest budget", 800_000, "Highest budget of project records"),
    ("total budget", 1_050_000, "Total budget of project records")])
def test_how_it_stands(w, question, value, reading):
    got = w.ask(question)
    assert got["worked_out"]["value"] == value and reading in got["answer"], got["answer"]


def test_split_by_what_it_is_about(w):
    assert w.groups("billable hours by employee") == [("Sana", 15), ("Ravi", 6)]
    assert w.groups("unpaid invoices by client") == [("Kora", 350)]


def test_closed_in_a_month_is_asked_back(w):
    got = w.ask("how many tickets closed in October 2026")
    assert "closed or another date" in got["answer"] and not got.get("worked_out")


def test_a_word_without_such_a_column_is_still_not_understood(w):
    assert "“delivered”" in w.ask("how many tickets are delivered")["answer"]


def test_a_hidden_date_or_flag_answers_nothing(w):
    types = {t["name"]: t["id"] for t in w.c.get(f"/api/dg/workspaces/{w.ws}/ontology").json()["object_types"]}
    for kind, prop in (("Invoice", "paidOn"), ("Timesheet", "billable")):
        r = w.c.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{types[kind]}/visibility", json={"property": prop, "visible_to": "owner"}, headers=H)
        assert r.status_code == 200, r.text
    viewer = w.dg.new_user("viewer@example.com")
    assert w.c.post(f"/api/dg/workspaces/{w.ws}/members", json={"email": "viewer@example.com", "role": "viewer"}, headers=H).status_code == 200
    for question in ("how many invoices are paid", "total of unpaid invoices", "total billable hours"):
        got = w.ask(question, viewer)
        assert "worked_out" not in got and "paid on" not in got["answer"] and "is yes" not in got["answer"]
