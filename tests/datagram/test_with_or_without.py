"""Questions about whether anything is linked: clients without tickets. All names and numbers are made up."""
from __future__ import annotations

import pytest

from .test_asked_numbers import Asker, H, table


@pytest.fixture
def w(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Clients.csv", "Client ID,Client Name,Sector", [("CL1", "Blue Fern", "Travel"), ("CL2", "Kora", "Health"), ("CL3", "Tarang", "Health")]),
                   table("Tickets.csv", "Ticket,Client ID,Priority", [(101, "CL1", "High"), (102, "CL2", "Low"), (103, "CL2", "High")]),
                   table("Invoices.csv", "Invoice No,Client,Amount", [("I/1", "Blue Fern", 100), ("I/2", "Kora", 200)])])
    return Asker(dg, ws)


@pytest.mark.parametrize("question, value, names", [
    ("clients without tickets", 1, ["Tarang"]), ("Which clients have no tickets?", 1, ["Tarang"]), ("clients who don't have any tickets", 1, ["Tarang"]),
    ("clients with tickets", 2, ["Blue Fern", "Kora"]), ("Health clients with tickets", 1, ["Kora"]), ("travel clients without tickets", 0, []),
    ("how many clients have tickets", 2, []), ("how many clients have no tickets", 1, [])])
def test_with_or_without(w, question, value, names):
    got = w.ask(question)
    assert got["worked_out"]["value"] == value, got["answer"]
    assert [n for n in ("Blue Fern", "Kora", "Tarang") if n in got["answer"]] == names
    assert len(got["nodes"]) == value


def test_without_a_link_it_says_so(w):
    got = w.ask("clients without invoices")
    assert "are not linked to each other" in got["answer"] and "worked_out" not in got


@pytest.mark.parametrize("question", ["clients with tickets above 5", "clients without a phone", "clients without urgent tickets", "blue clients without tickets and invoices"])
def test_what_is_not_understood_gives_no_number(w, question):
    assert "worked_out" not in w.ask(question)


def test_the_answer_can_be_kept_as_a_metric(w):
    got = w.ask("clients without tickets")["worked_out"]
    assert got["can_keep"]
    r = w.c.put(f"/api/dg/workspaces/{w.ws}/measures", json=got["definition"], headers=H)
    assert r.status_code == 200, r.text
