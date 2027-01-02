"""Registers number their papers from 1, each for itself, and many files count their rows. All names and numbers are made up."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram.discovery import counts_rows, is_paper, paper_concept, plan_table
from dragdata.datagram.profiling import profile_column


class Empty:
    def __init__(self, dg):
        self.c, self.ws = dg.client, dg.workspace()

    def get(self, path):
        r = self.c.get(f"/api/dg/workspaces/{self.ws}/{path}")
        assert r.status_code == 200, r.text
        return r.json()


@pytest.fixture
def w(dg):
    return Empty(dg)


def csv(name, *lines):
    return [(name, ("\n".join(lines) + "\n").encode())]


def types(w):
    return {t["name"]: t for t in w.get("ontology")["object_types"]}


def records(w, name):
    return w.get(f"objects?type_id={types(w)[name]['id']}&limit=200")["items"]


def plan(name, columns, *rows, concepts=()):
    rows = [dict(zip(columns, r)) for r in rows]
    return plan_table(name, columns, {c: profile_column(c, [r[c] for r in rows]) for c in columns}, set(concepts), rows=rows)


SALES = csv("Sales Register.csv", "Date,Particulars,Vch No.,Gross Total", *[f"2026-10-{i:02d},Party {i % 4},{i},{i * 100}" for i in range(1, 13)])
RECEIPTS = csv("Receipts.csv", "Date,Particulars,Vch No.,Amount", *[f"2026-11-{i:02d},Party {i % 3},{i},{i * 90}" for i in range(1, 9)])


@pytest.mark.parametrize("order", [(SALES, RECEIPTS), (RECEIPTS, SALES)])
def test_sale_12_and_receipt_12_are_two_records(dg, w, order):
    for files in order:
        dg.upload(w.ws, files)
    found = types(w)
    assert {n: (t["key_property"], t["object_count"]) for n, t in found.items()} == {"Sale": ("vchNo", 12), "Receipt": ("vchNo", 8)}
    assert "amount" not in {p["name"] for p in found["Sale"]["properties"]}


def test_the_next_month_adds_to_the_same_register(dg, w):
    dg.upload(w.ws, SALES)
    dg.upload(w.ws, csv("Sales Register Nov.csv", "Date,Particulars,Vch No.,Gross Total", "2026-10-12,Party 0,12,1250", "2026-11-01,Party 1,13,1300"))
    sales = {r["key"]: r for r in records(w, "Sale")}
    assert len(sales) == 13 and set(types(w)) == {"Sale"}


@pytest.mark.parametrize("lines_first", [True, False])
def test_the_lines_of_a_sale_link_to_it(dg, w, lines_first):
    lines = csv("Item wise sales.csv", "Vch No.,Item,Qty", "1,Wire,5", "1,Bulb,2", "2,Wire,9", "2,Bulb,9")
    for files in (lines, SALES) if lines_first else (SALES, lines):
        dg.upload(w.ws, files)
    assert {n: t["object_count"] for n, t in types(w).items()} == {"Sale": 12, "SaleLine": 4}
    link, = w.get("ontology")["link_types"]
    assert (link["name"], link["via_property"]) == ("SaleLine → Sale", "Vch No.")
    assert not any(r["stub"] for r in records(w, "Sale"))


def test_a_workspace_that_keeps_vouchers_together_goes_on():
    """Its older files were read that way, so a later one may not start a second copy of the same sales."""
    old = plan("Sales Register", ["Vch No.", "Total"], ("1", 5), ("2", 6), concepts={"vch"})
    assert (old.concept, old.key_column) == ("vch", "Vch No.")


def test_row_1_of_the_stock_is_not_row_1_of_the_staff(dg, w):
    dg.upload(w.ws, csv("Stock.csv", "S.No,Item,Closing Qty", *[f"{i},Item {i},{i * 3}" for i in range(1, 9)]))
    dg.upload(w.ws, csv("Staff.csv", "Sr. No.,Employee,Salary", *[f"{i},Person {i},{i * 1000}" for i in range(1, 7)]))
    found = types(w)
    assert {n: (t["key_property"], t["object_count"]) for n, t in found.items()} == {"Stock": ("item", 8), "Staff": ("employee", 6)}
    kept = w.get("datasets")
    assert {c["name"] for d in kept.get("items", kept) for c in d["columns"]} >= {"S.No", "Sr. No."}  # the table still shows it


def test_a_row_is_the_same_wherever_it_stands(dg, w):
    dg.upload(w.ws, csv("Notes.csv", "S.No,Shop,Note", "1,Pune,late", "2,Pune,paid", "3,Thane,late"))
    dg.upload(w.ws, csv("Notes 2.csv", "S.No,Shop,Note", "1,Thane,late", "2,Pune,paid", "3,Pune,new"))
    (name, t), = types(w).items()
    assert (t["key_property"], t["object_count"]) == (None, 4)


@pytest.mark.parametrize("column,values,counts", [
    ("S.No", [1, 2, 3], True), ("Sl No", [7, 9, 12], True), ("SNo.", [1, 2, 3], True), ("Serial No", [1, 2, 3], True),
    ("Serial No", [88123, 88124, 90001], False), ("S.No", ["A1", "A2", "A3"], False), ("Line No", [1, 2, 1], False), ("No.", [1, 2, 3], False)])
def test_what_only_counts_the_rows(column, values, counts):
    assert counts_rows(column, profile_column(column, values)) is counts


@pytest.mark.parametrize("column,paper", [
    ("Vch No.", True), ("Ref. No.", True), ("Vch/Bill No", True), ("Document No", True),
    ("Bill No", False), ("Invoice No", False), ("voucher_id", False), ("Supplier Invoice No.", False), ("No.", False), ("Customer Ref", False)])
def test_numbers_that_do_not_say_of_what(column, paper):
    assert is_paper(column) is paper


@pytest.mark.parametrize("name,concept", [
    ("Sales Register", "sale"), ("Receipt Vouchers", "receipt"), ("Day Book", "day book"), ("Bills Receivable", "receivable"), ("Sales Lines", "sale line"), ("Line Items", "item"), ("export1", "voucher entry")])
def test_the_register_says_what_it_holds(name, concept):
    assert paper_concept(name, "Vch No.") == concept


def test_a_number_beside_a_better_one_is_a_property():
    p = plan("Purchases", ["Invoice No", "Ref. No.", "Total"], ("A1", "77", 5), ("A2", None, 6), ("A3", "78", 7))
    assert p.key_column == "Invoice No" and p.link_concepts() == [] and {m.column: m.kind for m in p.mappings}["Ref. No."] == "property"


def test_a_bill_is_not_called_by_its_customer():
    bills = plan("Bills Receivable", ["Ref. No.", "Party Name", "Due"], ("1", "Asha", 5), ("2", "Asha", 6), ("3", "Ravi", 7))
    assert bills.title_column is None
    parties = plan("Parties", ["Party ID", "Party Name"], ("1", "Asha"), ("2", "Asha"), ("3", "Ravi"))
    assert parties.title_column == "Party Name"


def test_two_lines_for_the_same_item_are_no_duplicates(dg, w):
    items = ["Copper Wire Roll", "Ceiling Fan White", "Switch Board Panel"]
    dg.upload(w.ws, csv("Item wise sales.csv", "Vch No.,Item Name,HSN,Qty", *[f"{i // 2},{items[i % 3]},85{i % 3},{i + 5}" for i in range(24)]))
    with dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.review_tasks).where(T.review_tasks.c.kind == "duplicate")).scalar_one() == 0


def test_a_list_without_a_key_still_shows_its_duplicates(dg, w):
    names = [f"{a} {b}" for a in ("Kaveri", "Narmada", "Godavari", "Tapti") for b in ("Plywood", "Ceramics", "Sarees")]
    dg.upload(w.ws, csv("Shops.csv", "City,Shop Name", *[f"Pune,{n}" for n in names], "Nashik,Kaveri Plywood"))
    with dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.review_tasks).where(T.review_tasks.c.kind == "duplicate")).scalar_one() == 1


def test_the_lines_in_a_file_of_sales_lines_link_to_the_sale(dg, w):
    dg.upload(w.ws, SALES)
    dg.upload(w.ws, csv("Sales Lines.csv", "Vch No.,Item,Qty", "1,Copper Wire,5", "1,LED Bulb,2", "2,Copper Wire,7"))
    found = types(w)
    assert {n: t["object_count"] for n, t in found.items()} == {"Sale": 12, "SaleLine": 3}
    assert dg.count(T.links) == 3


def test_another_number_does_not_take_the_place_of_a_known_voucher_number():
    rows = [(i, i * 10, 500 + i) for i in range(1, 7)]
    p = plan("Sales Register", ["Vch No.", "Ref. No.", "Amount"], *rows, concepts={"vch"})
    assert (p.concept, p.key_column) == ("vch", "Vch No.")


def test_rows_from_before_keep_their_identity(dg, w, monkeypatch):
    """A workspace in which the number of the row is a property already: the same rows in another order are the same records."""
    from dragdata.datagram import discovery
    rows = ["Pune,1,late", "Pune,2,paid", "Thane,3,late"]
    with monkeypatch.context() as m:
        m.setattr(discovery, "counts_rows", lambda column, profile: False)
        dg.upload(w.ws, csv("Notes.csv", "City,SNo,Note", *rows))
    (name, before), = types(w).items()
    assert before["object_count"] == 3 and "sno" in {p["name"] for p in before["properties"]}
    dg.upload(w.ws, csv("Notes 2.csv", "City,SNo,Note", *reversed(rows)))
    assert {n: t["object_count"] for n, t in types(w).items()} == {name: 3}


def test_what_was_asked_about_lines_is_closed_when_there_are_enough_to_tell(dg, w):
    items = ["Copper Wire Roll", "Ceiling Fan White", "Switch Board Panel"]

    def asked():
        with dg.rt.engine.connect() as conn:
            q = T.review_tasks.c
            return conn.execute(sa.select(sa.func.count()).select_from(T.review_tasks).where(q.kind == "duplicate", q.status == "open")).scalar_one()
    lines = [f"{i // 2},{items[i % 3]},85{i % 3},{i + 5}" for i in range(24)]
    dg.upload(w.ws, csv("Item wise sales.csv", "Vch No.,Item Name,HSN,Qty", *lines[:9]))
    assert asked() > 0
    dg.upload(w.ws, csv("Item wise sales May.csv", "Vch No.,Item Name,HSN,Qty", *lines[9:]))
    from datetime import timedelta

    from dragdata.datagram import matching
    with dg.rt.engine.begin() as conn:
        conn.execute(matching.S.update().values(look_at=T.now() - timedelta(minutes=1)))
    while matching.look_one(dg.rt.engine):
        pass
    assert asked() == 0


@pytest.mark.parametrize("head, first, second", [
    ("Employee,Type,From,Days", "Ravi Kale,Sick,2026-10-06,2", "Ravi Kale,Casual,2026-11-06,1"),
    ("Emp Code,Type,From,Days", "E01,Sick,2026-10-06,2", "E01,Casual,2026-11-06,1")])
def test_the_next_leave_of_a_person_does_not_replace_the_first(dg, w, head, first, second):
    dg.upload(w.ws, csv("Leave Oct.csv", head, first, "E02,Casual,2026-10-12,1"))
    dg.upload(w.ws, csv("Leave Nov.csv", head, second, "E02,Casual,2026-11-12,1"))
    assert types(w)["Leave"]["object_count"] == 4 and types(w)["Leave"]["key_property"] is None


def test_payments_are_linked_to_their_customer_and_are_no_customers(dg, w):
    dg.upload(w.ws, csv("customers.csv", "customer_id,name", "C1,Asha", "C2,Balaji"))
    for month in (10, 11):
        dg.upload(w.ws, csv(f"payments_{month}.csv", "customer_id,paid_on,amount", f"C1,2026-{month}-05,100", f"C2,2026-{month}-06,200"))
    assert {n: t["object_count"] for n, t in types(w).items()} == {"Customer": 2, "Payment": 4}
    assert [x["name"] for x in w.get("ontology")["link_types"]] == ["Payment → Customer"]


@pytest.mark.parametrize("name, columns, row, key", [
    ("payments", ["txn_id", "customer_id", "date"], ["T1", "C1", "2026-10-05"], "txn_id"),
    ("orders", ["order_id", "customer_id", "date"], ["O1", "C1", "2026-10-05"], "order_id"),
    ("employees", ["Employee", "Joined"], ["Ravi", "2020-01-05"], "Employee"),
    ("kyc", ["customer_id", "checked_on"], ["C1", "2026-10-05"], "customer_id"),
    ("payments", ["customer_id", "amount"], ["C1", 5], "customer_id")])
def test_what_still_identifies_a_row(name, columns, row, key):
    assert plan(name, columns, row, [str(row[0]) + "x", *row[1:]]).key_column == key


def test_an_order_that_changes_keeps_its_history():
    got = plan("orders", ["order_id", "customer_id", "status", "effective_from"],
               ["O1", "C1", "open", "2026-01-01"], ["O1", "C1", "closed", "2026-02-01"], ["O2", "C2", "open", "2026-01-05"])
    assert got.key_column == "order_id" and got.period == ("effective_from", None)


def test_leave_is_no_history_of_a_person():
    got = plan("leave", ["Emp Code", "Type", "From"], ["E1", "Sick", "2026-01-01"], ["E1", "Casual", "2026-02-01"], ["E2", "Sick", "2026-01-05"])
    assert got.key_column is None
