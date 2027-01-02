"""Questions about numbers that nobody saved a metric for. All names and numbers are made up."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from dragdata.datagram import asked_numbers as N
from dragdata.datagram import db as T
from .conftest import says

H = {"x-datagram-client": "web"}
TODAY = date(2026, 12, 15)
SALES = [("2026-10-05", "Asha Stores", "S/1", 1000, 180, 1180), ("2026-10-20", "Balaji Traders", "S/2", 3000, 540, 3540),
         ("2026-11-02", "Asha Stores", "S/3", 500, 90, 590), ("2026-11-30", "Chetan Electricals", "S/4", 2000, 360, 2360)]
LINES = [("S/1", "Copper Wire", 6, 100, 600), ("S/1", "Copper Wire", 4, 100, 400), ("S/2", "LED Bulb", 30, 100, 3000), ("S/3", "Copper Wire", 5, 100, 500), ("S/4", "LED Bulb", 20, 100, 2000)]
RECEIPTS = [("2026-10-25", "Asha Stores", "R/1", 1180), ("2026-11-10", "Balaji Traders", "R/2", 40)]
BUYS = [("2026-10-01", "Mehta Metals", "INV-77", 700), ("2026-10-09", "Noor Lamps", "INV-12", 900)]


def table(name, head, rows):
    return name, ("\n".join([head, *(",".join(map(str, r)) for r in rows)]) + "\n").encode()


def days(n):
    return (TODAY - timedelta(n)).isoformat()


DUES = [("S/2", "Balaji Traders", 3500, days(40)), ("S/3", "Asha Stores", 590, days(5)), ("S/4", "Chetan Electricals", 2360, days(-10)), ("S/9", "Asha Stores", 0, days(90))]


@pytest.fixture
def w(dg, monkeypatch):
    real = T.now()
    monkeypatch.setattr(T, "now", lambda: real.replace(year=TODAY.year, month=TODAY.month, day=TODAY.day))
    ws = dg.workspace()
    dg.upload(ws, [table("Sales Register.csv", "Date,Particulars,Vch No.,Taxable Value,GST,Gross Total", SALES),
                   table("Item wise sales.csv", "Vch No.,Item Name,Qty,Rate,Amount", LINES),
                   table("Receipts.csv", "Date,Particulars,Vch No.,Amount", RECEIPTS),
                   table("Purchase Register.csv", "Date,Particulars,Supplier Invoice No.,Gross Total", BUYS),
                   table("Bills Receivable.csv", "Ref. No.,Party's Name,Pending Amount,Due on", DUES)])
    return Asker(dg, ws)


class Asker:
    def __init__(self, dg, ws):
        self.dg, self.c, self.ws = dg, dg.client, ws

    def ask(self, question, client=None):
        r = (client or self.c).post(f"/api/dg/workspaces/{self.ws}/ask", json={"question": question}, headers=H)
        assert r.status_code == 200, r.text
        return r.json()

    def value(self, question):
        return self.ask(question)["worked_out"]["value"]

    def groups(self, question):
        return [(g["group"], g["value"]) for g in self.ask(question)["worked_out"]["groups"]]


@pytest.mark.parametrize("question, value", [
    ("Total sales", 7670), ("total sales in October", 4720), ("Total sales in October 2026?", 4720), ("sales last month", 2950),
    ("Total sales to Asha Stores", 1770), ("How much did Asha Stores pay?", 1180), ("how much does asha owe", 590),
    ("total GST on sales", 1170), ("total taxable value of sales in FY 2026-27", 6500), ("How many sales in November", 2),
    ("average sale", 1917.5), ("sales above 2,000", 5900), ("how many sales above 2 thousand", 2), ("Total purchases", 1600),
    ("Which bills are overdue?", 4090), ("bills overdue by more than 30 days", 3500), ("how much is overdue", 4090),
    ("total quantity of LED Bulb sold", 50), ("Total sales in May", 0)])
def test_a_number(w, question, value):
    got = w.ask(question)
    assert (got["worked_out"]["value"] or 0) == value, got["answer"]
    assert "Read as: " in got["answer"]
    assert not value or says(f"{value:,}", got["answer"])


@pytest.mark.parametrize("question, groups", [
    ("Who owes the most?", [("Balaji Traders", 3500), ("Chetan Electricals", 2360), ("Asha Stores", 590)]),
    ("Which customers have not paid?", [("Balaji Traders", 3500), ("Chetan Electricals", 2360), ("Asha Stores", 590)]),
    ("Who owes the least", [("Asha Stores", 590), ("Chetan Electricals", 2360), ("Balaji Traders", 3500)]),
    ("total sales by customer", [("Balaji Traders", 3540), ("Chetan Electricals", 2360), ("Asha Stores", 1770)]),
    ("top 2 customers by sales", [("Balaji Traders", 3540), ("Chetan Electricals", 2360), ("Asha Stores", 1770)]),
    ("Which item sold the most?", [("LED Bulb", 5000), ("Copper Wire", 1500)]),
    ("sales per month", [("2026-10", 4720), ("2026-11", 2950)]),
    ("Which month had the lowest sales?", [("2026-11", 2950), ("2026-10", 4720)]),
    ("Who paid the most", [("Asha Stores", 1180), ("Balaji Traders", 40)]),
    ("who did we buy the most from", [("Noor Lamps", 900), ("Mehta Metals", 700)]),
    ("purchases by supplier", [("Noor Lamps", 900), ("Mehta Metals", 700)]),
    ("how many sales by customer", [("Asha Stores", 2), ("Balaji Traders", 1), ("Chetan Electricals", 1)]),
    ("which customers owe more than 2,000", [("Balaji Traders", 3500), ("Chetan Electricals", 2360)]),
    ("biggest sale", [("S/2", 3540), ("S/4", 2360), ("S/1", 1180), ("S/3", 590)])])
def test_a_number_for_each(w, question, groups):
    assert w.groups(question) == groups


@pytest.mark.parametrize("question, words", [
    ("Total sales in Jupiter", ["jupiter"]), ("sales not in October", ["not"]), ("total sales without GST", ["without"]),
    ("total sales and purchases", ["and"]), ("total sales by colour", ["colour"])])
def test_a_word_that_means_nothing_here_gives_no_number(w, question, words):
    got = w.ask(question)
    assert "worked_out" not in got
    assert got["answer"].startswith("I did not work this out")
    assert all(f"“{x}”" in got["answer"] for x in words)


def test_two_customers_are_not_added_up(w):
    got = w.ask("total sales to Asha Stores and Balaji Traders")
    assert "worked_out" not in got and "Asha Stores or Balaji Traders" in got["answer"]


def test_a_question_with_two_meanings_is_asked_back(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Sales.csv", "Sale ID,Customer,Amount,Total", [("S1", "Asha One", 5, 6), ("S2", "Asha Two", 7, 8)])])
    w = Asker(dg, ws)
    got = w.ask("sales by customer")
    assert "can mean" in got["answer"] and "amount" in got["answer"] and "total" in got["answer"]
    assert w.value("total amount of sales") == 12
    got = w.ask("how many sales to Asha")
    assert "Asha One or Asha Two" in got["answer"] and "worked_out" not in got


def test_balances_after_each_entry_are_not_added_up(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Bank statement.csv", "Entry ID,Txn Date,Narration,Debit,Credit,Balance",
                         [("E1", "2026-10-01", "From A", "", 50, 150), ("E2", "2026-10-02", "To B", 20, "", 130)])])
    w = Asker(dg, ws)
    assert "worked_out" not in w.ask("total balance of statements")
    titles = [s["definition"]["title"] for s in w.c.get(f"/api/dg/workspaces/{ws}/measures/suggestions").json()["items"]]
    assert not [t for t in titles if "balance" in t.lower()]


def test_what_is_hidden_is_neither_used_nor_named(w):
    types = {t["name"]: t for t in w.c.get(f"/api/dg/workspaces/{w.ws}/ontology").json()["object_types"]}
    for prop in ("pendingAmount", "partySName"):
        r = w.c.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{types['Receivable']['id']}/visibility", json={"property": prop, "visible_to": "owner"}, headers=H)
        assert r.status_code == 200, r.text
    viewer = w.dg.new_user("viewer@example.com")
    r = w.c.post(f"/api/dg/workspaces/{w.ws}/members", json={"email": "viewer@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 200, r.text
    got = w.ask("who owes the most", viewer)
    assert "worked_out" not in got and not says("3,500", str(got)) and "pending" not in str(got)
    assert w.groups("who owes the most")[0] == ("Balaji Traders", 3500)


def test_an_answer_can_be_kept_as_a_metric_of_its_own(w):
    made = w.ask("total sales in October")["worked_out"]
    other = w.ask("total sales in November")["worked_out"]
    assert made["can_keep"] and made["definition"]["name"] != other["definition"]["name"]
    r = w.c.put(f"/api/dg/workspaces/{w.ws}/measures", json=made["definition"], headers=H)
    assert r.status_code == 200, r.text
    kept = w.c.get(f"/api/dg/workspaces/{w.ws}/measures").json()["items"]
    assert [(m["title"], m["result"]["value"]) for m in kept] == [("Gross total of sale records, where date from 2026-10-01 to 2026-10-31", 4720)]
    assert not w.ask("which customers owe more than 2,000")["worked_out"]["can_keep"]  # a metric has no limit on its groups


def test_questions_about_records_are_answered_as_before(w):
    assert w.ask("how many sales")["answer"].startswith("4 Sale object(s)")
    assert w.ask("tell me about Asha Stores").get("worked_out") is None


@pytest.mark.parametrize("text, since, before", [
    ("in january", "2026-01-01", "2026-02-01"), ("in dec", "2026-12-01", "2027-01-01"), ("last month", "2026-11-01", "2026-12-01"),
    ("this year", "2026-01-01", "2027-01-01"), ("last 7 days", "2026-12-09", "2026-12-16"), ("yesterday", "2026-12-14", "2026-12-15"),
    ("december 2025", "2025-12-01", "2026-01-01"), ("fy 2025-26", "2025-04-01", "2026-04-01")])
def test_periods(text, since, before):
    assert N._period(text, TODAY) == (date.fromisoformat(since), date.fromisoformat(before), " ")


def test_last_month_in_january():
    assert N._period("last month", date(2027, 1, 2))[:2] == (date(2026, 12, 1), date(2027, 1, 1))


def test_a_financial_year_of_two_parts_that_do_not_follow_is_not_read():
    assert N._period("fy 2026-29", TODAY)[0] is None


# --------------------------------------------------------------------------- values of linked records
CUSTOMERS = [("C1", "Asha Stores", "Pune", "Retail"), ("C2", "Balaji Traders", "Surat", "Wholesale"), ("C3", "Chetan Electricals", "Pune", "Wholesale")]
ORDERS = [("O1", "C1", "2026-10-05", 100), ("O2", "C2", "2026-10-06", 400), ("O3", "C3", "2026-11-02", 250), ("O4", "C1", "2026-11-09", 50), ("O5", "", "2026-11-10", 7)]


@pytest.fixture
def linked(dg, monkeypatch):
    real = T.now()
    monkeypatch.setattr(T, "now", lambda: real.replace(year=TODAY.year, month=TODAY.month, day=TODAY.day))
    ws = dg.workspace()
    dg.upload(ws, [table("Customers.csv", "Customer ID,Customer Name,City,Segment", CUSTOMERS)])
    dg.upload(ws, [table("Orders.csv", "Order ID,Customer ID,Order Date,Amount", ORDERS)])
    return Asker(dg, ws)


@pytest.mark.parametrize("question, groups", [
    ("total orders by city", [("Surat", 400), ("Pune", 400), (None, 7)]),
    ("total orders by customer city", [("Surat", 400), ("Pune", 400), (None, 7)]),
    ("total orders by the customer's city", [("Surat", 400), ("Pune", 400), (None, 7)]),
    ("total orders by city of the customer", [("Surat", 400), ("Pune", 400), (None, 7)]),
    ("which segment has the highest orders", [("Wholesale", 650), ("Retail", 150), (None, 7)]),
    ("total orders by segment in October", [("Wholesale", 400), ("Retail", 100)])])
def test_split_by_a_value_of_the_linked_record(linked, question, groups):
    got = linked.ask(question)["worked_out"]
    assert sorted((g["group"] or "", g["value"]) for g in got["groups"]) == sorted((g or "", v) for g, v in groups)
    assert got["split_by"].startswith("customer ") and not got["can_keep"]


@pytest.mark.parametrize("question, value", [
    ("total orders in Pune", 400), ("how many orders in Pune", 3), ("total orders of Asha Stores", 150), ("total wholesale orders in Pune", 250),
    ("total orders in Pune in November", 300)])
def test_only_those_of_a_linked_value(linked, question, value):
    got = linked.ask(question)
    assert got["worked_out"]["value"] == value, got["answer"]
    assert ("1 more order record(s) have no customer" in got["answer"]) == ("Read as" in got["answer"])


def test_a_word_that_no_linked_record_has_is_still_not_understood(linked):
    for question in ("total orders in Jupiter", "total orders by customer colour"):
        got = linked.ask(question)
        assert "worked_out" not in got and got["answer"].startswith("I did not work this out")


def test_a_linked_value_that_is_hidden_is_not_used(linked):
    types = {t["name"]: t for t in linked.c.get(f"/api/dg/workspaces/{linked.ws}/ontology").json()["object_types"]}
    r = linked.c.put(f"/api/dg/workspaces/{linked.ws}/ontology/types/{types['Customer']['id']}/visibility", json={"property": "city", "visible_to": "owner"}, headers=H)
    assert r.status_code == 200, r.text
    viewer = linked.dg.new_user("viewer@example.com")
    linked.c.post(f"/api/dg/workspaces/{linked.ws}/members", json={"email": "viewer@example.com", "role": "viewer"}, headers=H)
    for question in ("total orders by city", "total orders in Pune"):
        got = linked.ask(question, viewer)
        assert "worked_out" not in got and "Surat" not in str(got), got["answer"]
        assert "worked_out" in linked.ask(question)


def test_two_kinds_of_linked_records_with_a_city(dg):
    ws = dg.workspace()
    dg.upload(ws, [table("Customers.csv", "Customer ID,Customer Name,City", [c[:3] for c in CUSTOMERS])])
    dg.upload(ws, [table("Agents.csv", "Agent ID,Agent Name,City", [("A1", "Noor", "Pune"), ("A2", "Ravi", "Surat")])])
    dg.upload(ws, [table("Orders.csv", "Order ID,Customer ID,Agent ID,Amount", [("O1", "C1", "A2", 100), ("O2", "C2", "A1", 400)])])
    w = Asker(dg, ws)
    for question in ("total orders by city", "total orders in Pune"):
        got = w.ask(question)
        assert "worked_out" not in got and "agent city" in got["answer"] and "customer city" in got["answer"], got["answer"]
    assert sorted(w.groups("total orders by agent city")) == [("Pune", 400), ("Surat", 100)]


def test_a_customer_with_many_orders_has_no_one_value_of_them(linked):
    assert "worked_out" not in linked.ask("how many customers by order id")


def test_lines_of_a_sale_by_its_customer(w):
    assert w.groups("total quantity by customer") == [("Balaji Traders", 30), ("Chetan Electricals", 20), ("Asha Stores", 15)]
    assert w.groups("total quantity of copper wire by customer") == [("Asha Stores", 15)]


# --------------------------------------------------------------------------- what could be read wrongly
def asker(dg, *files):
    ws = dg.workspace()
    for f in files:
        dg.upload(ws, [table(*f)])
    return Asker(dg, ws)


def test_links_to_two_types_can_have_the_same_name(dg):
    w = asker(dg, ("Customers.csv", "Customer ID,Customer Name,City", [("C1", "Asha", "Pune")]), ("Agents.csv", "Agent ID,Agent Name,City", [("A1", "Ravi", "Goa")]),
              ("Orders.csv", "Order ID,Customer ID,Agent ID,Amount", [("O1", "C1", "A1", 10)]))
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.link_types.update().where(T.link_types.c.workspace_id == w.ws).values(name="belongs to"))
    assert w.groups("total orders by customer city") == [("Pune", 10)]
    assert w.groups("total orders by agent city") == [("Goa", 10)]


def test_two_columns_that_fit_as_well_are_asked_about(dg):
    w = asker(dg, ("Sales.csv", "Sale ID,Billing City,Shipping City,Amount", [("S1", "Pune", "Goa", 10), ("S2", "Goa", "Goa", 20)]))
    got = w.ask("total sales by city")
    assert "worked_out" not in got and "billing city or shipping city" in got["answer"]
    assert sorted(w.groups("total sales by billing city")) == [("Goa", 20), ("Pune", 10)]


INVOICES = [("I1", "2026-10-05", "2026-11-04", 100, 18, 100), ("I2", "2026-09-20", "2026-10-20", 400, 72, 400), ("I3", "2026-10-09", "2026-10-30", 50, 9, 0)]


@pytest.fixture
def invoices(dg, monkeypatch):
    real = T.now()
    monkeypatch.setattr(T, "now", lambda: real.replace(year=TODAY.year, month=TODAY.month, day=TODAY.day))
    return asker(dg, ("Invoices.csv", "Invoice ID,Invoice Date,Due Date,Amount,GST,Pending Amount", INVOICES))


def test_due_in_a_month_is_about_the_day_when_it_is_due(invoices):
    assert invoices.value("total invoices due in October 2026") == 400
    assert invoices.value("total pending of invoices in October 2026") == 100
    assert "invoice date or due date" in invoices.ask("total overdue invoices in October 2026")["answer"]


def test_a_number_that_the_question_names_is_the_one_that_is_added(invoices):
    assert invoices.value("total GST on overdue invoices") == 90
    assert invoices.value("total amount of overdue invoices") == 500


@pytest.mark.parametrize("debit, credit", [("Debit", "Credit"), ("Debits", "Credits")])
def test_balances_after_each_entry_are_never_added_up(dg, debit, credit):
    w = asker(dg, ("Entries.csv", f"Entry ID,{debit},{credit},Balance", [("E1", 0, 150, 150), ("E2", 20, 0, 130)]))
    assert "worked_out" not in w.ask("total balance of entries")


def test_who_may_not_see_the_debits_gets_no_total_of_balances_either(dg):
    w = asker(dg, ("Entries.csv", "Entry ID,Debit,Credit,Balance", [("E1", 0, 150, 150), ("E2", 20, 0, 130)]))
    tid = w.c.get(f"/api/dg/workspaces/{w.ws}/ontology").json()["object_types"][0]["id"]
    for name in ("debit", "credit"):
        r = w.c.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{tid}/visibility", json={"property": name, "visible_to": "owner"}, headers=H)
        assert r.status_code == 200, r.text
    viewer = dg.new_user("viewer@example.com")
    r = w.c.post(f"/api/dg/workspaces/{w.ws}/members", json={"email": "viewer@example.com", "role": "viewer"}, headers=H)
    assert r.status_code == 200, r.text
    got = w.ask("total balance of entries", viewer)
    assert "worked_out" not in got and not says(280, got["answer"])


def test_a_word_of_a_name_does_not_ask_for_a_total(dg):
    w = asker(dg, ("Customers.csv", "Customer ID,Customer Name", [("C1", "Total Supplies"), ("C2", "Acme Traders")]),
              ("Orders.csv", "Order ID,Customer ID,Customer Name,Amount", [("O1", "C1", "Total Supplies", 10), ("O2", "C1", "Total Supplies", 20), ("O3", "C2", "Acme Traders", 5)]))
    assert "worked_out" not in w.ask("orders for Total Supplies")
    assert w.value("total orders for Total Supplies") == 30
    assert w.value("how many orders for Total Supplies") == 2


def test_long_numbers_stay_exact(dg):
    w = asker(dg, ("Orders.csv", "Order ID,Amount", [("O1", 9007199254740993), ("O2", 9007199254740995)]))
    got = w.ask("how many orders above 9007199254740993")
    assert got["worked_out"]["value"] == 1 and "9,007,199,254,740,993" in got["answer"]
    assert "worked_out" not in w.ask("sales above " + "9" * 310)


def test_keeping_an_answer_never_replaces_a_metric(w):
    first, second = (w.ask("total sales in October")["worked_out"]["definition"]["name"] for _ in range(2))
    assert first != second
