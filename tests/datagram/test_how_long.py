"""How long something took: the days between the date when it began and the date when it was closed, delivered or paid."""
from __future__ import annotations

import pytest

from .test_asked_numbers import H, Asker, table

TICKETS = ("Tickets.csv", "Ticket,Client,Opened,Closed", [
    (101, "Kora", "2026-10-01 09:30", "2026-10-03 08:00"), (102, "Kora", "2026-10-03 10:00", "2026-10-09 18:00"),
    (103, "Fern", "2026-10-04 15:45", "2026-10-04 18:00"), (104, "Fern", "2026-10-05 10:00", "")])


def asker(dg, *files):
    ws = dg.workspace()
    dg.upload(ws, [table(*f) for f in files])
    return Asker(dg, ws)


@pytest.mark.parametrize("question, value", [
    ("average days to close a ticket", 2.67), ("how long does it take to close a ticket", 2.67), ("how many days does it take to close a ticket", 2.67),
    ("average time to close tickets for Kora", 4), ("average days to close tickets opened in October 2026", 2.67)])
def test_the_days_it_took(dg, question, value):
    got = asker(dg, TICKETS).ask(question)
    assert got.get("worked_out"), got["answer"]
    assert round(got["worked_out"]["value"], 2) == value
    assert "from opened to closed" in got["answer"]


def test_who_waits_longest_and_what_is_open_still(dg):
    got = asker(dg, TICKETS).ask("average days to close a ticket by client")
    assert [(g["group"], g["value"]) for g in got["worked_out"]["groups"]] == [("Kora", 4), ("Fern", 0)]
    assert "1 were left out" in got["answer"]


def test_the_longest_is_no_sum(dg):
    w = asker(dg, TICKETS)
    for question, first in (("longest time to close a ticket", ("102", 6)), ("which client has the longest time to close a ticket", ("Kora", 6)),
                            ("which client has the shortest time to close a ticket", ("Fern", 0))):
        g = w.ask(question)["worked_out"]["groups"][0]
        assert (str(g["group"]), g["value"]) == first


def test_a_month_can_be_that_of_either_date(dg):
    w = asker(dg, TICKETS)
    assert "opened or closed in that time" in w.ask("average days to close a ticket in October 2026")["answer"]
    assert w.value("how long does it take to close tickets closed in October 2026") == pytest.approx(2.67, abs=0.01)


def test_a_hidden_date_is_not_told(dg):
    w = asker(dg, TICKETS)
    kind = next(t["id"] for t in w.c.get(f"/api/dg/workspaces/{w.ws}/ontology").json()["object_types"] if t["name"] == "Ticket")
    assert w.c.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{kind}/visibility", json={"property": "closed", "visible_to": "owner"}, headers=H).status_code == 200
    viewer = dg.new_user("viewer@example.com")
    assert w.c.post(f"/api/dg/workspaces/{w.ws}/members", json={"email": "viewer@example.com", "role": "viewer"}, headers=H).status_code == 200
    question = "average days to close a ticket"
    assert w.ask(question)["worked_out"] and "worked_out" not in w.ask(question, viewer)


def test_two_beginnings_are_asked_back(dg):
    w = asker(dg, ("Orders.csv", "Order No,Order date,Packed on,Delivered on", [(1, "2026-10-01", "2026-10-02", "2026-10-05")]))
    assert "since order date or packed on" in w.ask("average days to deliver an order")["answer"]


def test_without_such_a_date_there_is_no_answer(dg):
    w = asker(dg, ("Visits.csv", "Visit,Client,Date", [(1, "Kora", "2026-10-01")]))
    assert "worked_out" not in w.ask("average days to close a visit")


def test_a_column_that_says_it_goes_first(dg):
    w = asker(dg, ("Tickets.csv", "Ticket,Opened,Closed,Days to close", [(1, "2026-10-01", "2026-10-05", 3), (2, "2026-10-02", "2026-10-09", 5)]))
    assert w.value("average days to close a ticket") == 4
