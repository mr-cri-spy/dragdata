"""Who or what has the most: counted for records, added up for days and hours, and never a sum of ticket numbers."""
from __future__ import annotations

import pytest

from .test_asked_numbers import Asker, table

FILES = (
    ("Tickets.csv", "Ticket,Client,Assignee,Opened", [(101, "Kora", "Ravi", "2026-10-01"), (102, "Kora", "Sana", "2026-10-02"), (900, "Fern", "Ravi", "2026-10-03")]),
    ("Leave.csv", "Employee,Type,From,Days", [("Ravi", "Sick", "2026-10-01", 1), ("Ravi", "Casual", "2026-10-06", 1), ("Sana", "Casual", "2026-10-12", 5)]),
    ("Timesheet.csv", "Date,Employee,Hours", [("2026-10-01", "Ravi", 6), ("2026-10-02", "Sana", 4), ("2026-10-03", "Sana", 4)]),
    ("Orders.csv", "Order No,Date,Customer,Salesman,Amount", [(1, "2026-10-01", "Kora", "Ravi", 900), (2, "2026-10-02", "Fern", "Sana", 100), (3, "2026-10-03", "Fern", "Sana", 100)]),
)


@pytest.fixture
def firm(dg):
    ws = dg.workspace()
    dg.upload(ws, [table(*f) for f in FILES])
    return Asker(dg, ws)


def groups(got):
    return [(g["group"], g["value"]) for g in got["worked_out"]["groups"]]


@pytest.mark.parametrize("question, first", [
    ("which client has the most tickets", ("Kora", 2)),
    ("which assignee has the most tickets", ("Ravi", 2)),
    ("which client has the fewest tickets", ("Fern", 1)),
    ("which customer has the most orders", ("Fern", 2)),
    ("who took the most leave", ("Sana", 5)),
    ("who took the most leaves", ("Ravi", 2)),
    ("who worked the most hours", ("Sana", 8)),
    ("who spent the most hours", ("Sana", 8)),
    ("total leave by employee", ("Sana", 5)),
])
def test_the_most(firm, question, first):
    got = firm.ask(question)
    assert got.get("worked_out"), got["answer"]
    assert groups(got)[0] == first, got["answer"]


def test_a_number_of_a_record_is_never_added_up(firm):
    for question in ("total tickets by client", "total ticket", "average ticket by client", "biggest ticket"):
        answer = firm.ask(question)["answer"]
        assert not any(n in answer for n in ("203", "900", "1103", "1,103")), answer


def test_how_many_days_are_days(firm):
    assert firm.value("how many days of leave did Ravi take") == 2
    assert firm.value("how many hours did Sana work") == 8
    assert firm.value("how many leaves did Ravi take") == 2


def test_who_can_be_the_client_or_the_one_who_works_on_it(firm):
    assert "client or assignee" in firm.ask("who has the most tickets")["answer"]


def test_who_sold_is_not_who_bought(firm):
    assert groups(firm.ask("who sold the most"))[0] == ("Ravi", 900)
    assert groups(firm.ask("who bought the most"))[0] == ("Kora", 900)


def test_days_of_leave_are_not_worked(firm):
    assert "worked_out" not in firm.ask("who worked the most days")


def test_taken_can_be_a_value(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Leave.csv", "Employee,From,Status", [("Ravi", "2026-10-01", "Taken"), ("Sana", "2026-10-06", "Cancelled")])])
    assert Asker(dg, ws).value("how many leaves are taken") == 1


def test_a_first_name_is_enough(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Leave.csv", "Employee,From,Days", [("Ravi Kale", "2026-10-01", 2), ("Sana Shaikh", "2026-10-06", 5)])])
    assert Asker(dg, ws).value("how many days of leave did Ravi take") == 2


def test_work_and_taken_are_dropped_only_as_verbs(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Leave.csv", "Employee,Type,From,Status,Days", [("Ravi", "Work From Home", "2026-10-01", "Approved", 2), ("Sana", "Sick", "2026-10-06", "Cancelled", 5)]),
                   table("Sales.csv", "Bill,Date,Customer,Amount", [(1, "2026-10-01", "Office Supplies", 900), (2, "2026-10-02", "Kora", 100)])])
    w = Asker(dg, ws)
    assert w.value("total days of leave for Work From Home") == 2
    assert "worked_out" not in w.ask("total sales for Work Supplies")
    for question in ("how many leaves are taken", "how many leaves have been taken"):
        answer = w.ask(question)
        assert "worked_out" not in answer and "taken" in answer["answer"]
    assert w.value("how many leaves has Ravi taken") == 1


def test_days_and_hours_of_an_order_are_not_its_worth(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Orders.csv", "Order No,Date,Customer,Salesman,Hours,Amount", [
        (1, "2026-10-01", "Kora", "Ravi", 2, 900), (2, "2026-10-02", "Fern", "Sana", 9, 100), (3, "2026-10-03", "Fern", "Sana", 9, 50)])])
    w = Asker(dg, ws)
    assert groups(w.ask("who sold the most"))[0] == ("Ravi", 900)
    assert w.value("total order") == 1050 and w.value("total revenue") == 1050
    assert groups(w.ask("which customer has the most orders by amount"))[0] == ("Kora", 900)
    assert groups(w.ask("which customer has the most orders by hours"))[0] == ("Fern", 18)
    assert groups(w.ask("which customer has the most orders"))[0] == ("Fern", 2)
