"""Lists of how things stood on one day, such as dues or stock: the next one takes its place. All names are made up."""
from __future__ import annotations

import io
from itertools import permutations

import openpyxl
import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import valid_time as V
from dragdata.datagram.extract.tabular import extract_csv, extract_xlsx

from .test_actions import Client

OCT, NOV, DEC = "31-Oct-2026", "30-Nov-2026", "31-Dec-2026"


def dues(day, *rows, title="Ageing as on"):
    return "\n".join(["Orbit Plastics,,", f"{title} {day},,", "Party,Total Due,Over 90 days", *rows]).encode()


SHEETS = {"Ageing Oct.csv": dues(OCT, "Asha Stores,1500,0", "Balaji Traders,750,50"),
          "Ageing Nov.csv": dues(NOV, "Balaji Traders,900,80", "Chitra Mart,200,0"),
          "Ageing Dec.csv": dues(DEC, "Asha Stores,10,0", "Chitra Mart,300,0")}


@pytest.fixture
def w(dg, monkeypatch):
    monkeypatch.setattr(V, "today", lambda: "2027-01-02")
    return Client(dg)


def load(w, *names):
    for n in names:
        w.dg.upload(w.ws, [(n, SHEETS[n])])


def things(w, prop="totalDue"):
    return {o["title"]: w.get(f"objects/{o['id']}")["object"]["properties"].get(prop) for o in w.get("objects?size=200")["items"]
            if o["title"] not in ("Asha Trader", "Asha Traders", "Bharat Foods")}  # these are in every workspace of the tests


def conflicts(w):
    return [r["title"] for r in w.get("reviews")["items"] if r["kind"] == "conflict"]


def ask(w, question):
    return w.call("POST", "ask", {"question": question})["answer"]


@pytest.mark.parametrize("title, head, day", [
    ("Ageing as on 31-Oct-2026", "Party,Due", "2026-10-31"), ("Stock Summary as at 31st October 2026", "Item,Qty", "2026-10-31"),
    ("Closing stock As On Date: 31/10/2026", "Item,Qty", "2026-10-31"), ("Balances as of 2026-10-31 00:00:00", "Ledger,Amount", "2026-10-31"),
    ("Bills outstanding as on 31.10.26", "Bill Date,Bill No", "2026-10-31"), ("As on October 31 2026", "Item,Closing Balance", "2026-10-31"),
    ("Trial Balance as on 31-Oct-2026", "Ledger,Debit", "2026-10-31"),
    ("Sales register as on 31-Oct-2026", "Date,Bill No", None), ("Statement as on 31-Oct-2026", "Date,Balance", None),
    ("Customers as on 31-Oct-2026", "Code,City", None), ("Stock from 1-Oct-2026 to 31-Oct-2026", "Item,Qty", None),
    *((t, "Item,Qty", None) for t in ("Stock as on 31102026", "Stock as on 20261031", "Stock as on date : 10/2026", "Stock as of 12500")),
    ("Statement of balance as on 31-Oct-2026", "PostingDate,Debit", None), ("Stock as on 31-Oct-2026 and as on 30-Nov-2026", "Item,Qty", None), ("Stock as on yesterday", "Item,Qty", None)])
def test_which_lists_are_for_a_day(title, head, day):
    t = extract_csv(f"Orbit,,\n{title},,\nName,{head}\nAsha,5,6\nBala,7,8\n".encode(), "x.csv", 100).tables[0]
    assert t.as_on == day and bool(t.series) == bool(day) == any("how things stood" in n for n in t.notes)


def test_only_the_day_may_differ():
    def kind(name, title, head="Item,Qty"):
        return extract_csv(f"Orbit,\n{title},\n{head}\nA,5\nB,7\n".encode(), name, 100).tables[0].series
    one = kind("Stock Oct-26.csv", "Stock as on 31-Oct-2026")
    assert one and one == kind("Stock November (2).csv", "Stock as on 30/11/2026")
    others = [kind("Stock Bhosari.csv", "Stock as on 30-Nov-2026"), kind("Stock.csv", "Stock of Bhosari as on 30-Nov-2026"),
              kind("Stock.csv", "Stock as on 30-Nov-2026", "Item,Value"), kind("Marble Stock.csv", "Stock as on 30-Nov-2026"),
              kind("Decor Stock.csv", "Stock as on 30-Nov-2026")]
    assert len({one, *others}) == 6
    for by in " _-":
        names = [by.join(["Outstanding", *day]) + ".csv" for day in (("31st", "Oct"), ("30th", "Nov"), ("2nd", "Dec", "2026"))]
        assert len({kind(n, "Stock as on 31-Oct-2026") for n in names}) == 1


def book(**sheets):
    made = openpyxl.Workbook()
    made.remove(made.active)
    for name, (day, *rows) in sheets.items():
        made.create_sheet(name)
        for r in ([f"Stock as on {day}"], ["item_id", "Qty"], *rows):
            made[name].append(r)
    out = io.BytesIO()
    made.save(out)
    return out.getvalue()


def test_the_name_of_an_only_sheet_counts():
    def kind(**sheets):
        return [t.series for t in extract_xlsx(book(**sheets), "Stock.xlsx", 100).tables]
    main, other = ("31-Oct-2026", ["I1", 5]), ("30-Nov-2026", ["I1", 7])
    assert kind(Main=main) == kind(Main=other) != kind(Bhosari=other)


def test_two_lists_in_one_workbook_do_not_take_turns(w):
    w.dg.upload(w.ws, [("Stock.xlsx", book(Main=("31-Oct-2026", ["I1", 5], ["I2", 6]), Bhosari=("30-Nov-2026", ["I1", 9], ["I2", 6])))])
    assert conflicts(w) == ["Conflicting qty for I1"]


@pytest.mark.parametrize("empty", ["", "Total,0,0\n"])
@pytest.mark.parametrize("same_name", [True, False])
def test_a_list_with_nobody_in_it_ends_the_one_before(w, empty, same_name):
    load(w, "Ageing Oct.csv")
    kinds = [t["name"] for t in w.get("ontology")["object_types"]]
    w.dg.upload(w.ws, [("Ageing Oct.csv" if same_name else "Ageing Nov.csv", dues(NOV) + b"\n" + empty.encode())])
    assert set(things(w).values()) <= {None} and [t["name"] for t in w.get("ontology")["object_types"]] == kinds
    assert w.get("datasets")["items"] and not conflicts(w)
    f = {x["filename"]: x["id"] for x in w.get("files")["items"]}
    if not same_name:
        w.call("DELETE", f"files/{f['Ageing Nov.csv']}")
        assert things(w) == {"Asha Stores": 1500, "Balaji Traders": 750}


@pytest.mark.parametrize("order", list(permutations(SHEETS)))
def test_the_last_day_counts_in_any_order(w, order):
    load(w, *order)
    assert things(w) == {"Asha Stores": 10, "Balaji Traders": None, "Chitra Mart": 300} and not conflicts(w)
    assert ask(w, "total due").startswith("310")


def test_an_earlier_day_can_be_asked_for(w):
    load(w, *SHEETS)
    oid = {o["title"]: o["id"] for o in w.get("objects?size=200")["items"]}
    def on(name, day):
        return (w.get(f"objects/{oid[name]}/timeline?on={day}")["on"]["values"].get("totalDue") or {}).get("value")
    assert [on("Balaji Traders", d) for d in ("2026-10-30", "2026-10-31", "2026-11-29", "2026-11-30", "2026-12-30", "2026-12-31")] == [None, 750, 750, 900, 900, None]
    assert [on("Asha Stores", d) for d in ("2026-11-15", "2026-12-05", "2027-01-01")] == [1500, None, 10]
    assert [(p["from"], p["to"]) for p in w.get(f"objects/{oid['Asha Stores']}/timeline")["periods"]] == [("2026-12-31", None), ("2026-10-31", "2026-11-29")]


def test_a_list_that_goes_gives_way_to_the_one_before(w):
    load(w, *SHEETS)
    f = {x["filename"]: x["id"] for x in w.get("files")["items"]}
    w.call("DELETE", f"files/{f['Ageing Dec.csv']}")
    assert things(w) == {"Asha Stores": None, "Balaji Traders": 900, "Chitra Mart": 200}
    w.call("DELETE", f"files/{f['Ageing Nov.csv']}")
    assert things(w) == {"Asha Stores": 1500, "Balaji Traders": 750}
    with w.dg.rt.engine.connect() as conn:
        assert [s.until for s in conn.execute(sa.select(T.day_sheets))] == [None]


def test_the_same_day_twice_is_still_a_question(w):
    w.dg.upload(w.ws, [("Ageing.csv", dues(OCT, "Asha Stores,1500,0", "Balaji Traders,750,50"))])
    w.dg.upload(w.ws, [("Ageing (1).csv", dues(OCT, "Asha Stores,1400,0", "Balaji Traders,750,50"))])
    assert things(w)["Asha Stores"] == 1400 and conflicts(w) == ["Conflicting totalDue for Asha Stores"]


def test_who_is_in_only_one_of_two_lists_for_a_day_is_told(w):
    def told():
        return [q["message"] for d in w.get("datasets")["items"] for q in w.get(f"datasets/{d['id']}")["dataset"]["quality"] if q["code"] == "SAME_DAY_TWICE"]
    w.dg.upload(w.ws, [("Ageing.csv", dues(OCT, "Asha Stores,1500,0", "Balaji Traders,750,50"))])
    w.dg.upload(w.ws, [("Ageing (1).csv", dues(OCT, "Balaji Traders,750,50", "Chitra Mart,5,0"))])
    assert len(told()) == 1 and "2 record(s) are in only one" in told()[0]
    w.call("DELETE", f"files/{next(f['id'] for f in w.get('files')['items'] if f['filename'] == 'Ageing.csv')}")
    assert not told() and things(w) == {"Balaji Traders": 750, "Chitra Mart": 5}


def test_a_new_version_under_the_same_name(w):
    for day, due in ((OCT, 1500), (NOV, 700), (NOV, 650)):
        w.dg.upload(w.ws, [("Ageing.csv", dues(day, f"Asha Stores,{due},0", "Balaji Traders,5,0"))])
    assert things(w) == {"Asha Stores": 650, "Balaji Traders": 5} and not conflicts(w)


def test_rows_without_a_key_go_with_their_list(w):
    def stock(day, *rows):
        return "\n".join([f"Stock as on {day},,", "Item,Godown,Qty", *rows]).encode()
    w.dg.upload(w.ws, [("Stock Oct.csv", stock(OCT, "Bucket,Main,40", "Bucket,Bhosari,5", "Mug,Main,7", "Mug,Main,7"))])
    first = ask(w, "total qty")
    w.dg.upload(w.ws, [("Stock Nov.csv", stock(NOV, "Bucket,Main,30", "Bucket,Bhosari,5", "Mug,Main,9", "Mug,Bhosari,9"))])
    assert first.startswith("59, from 4 ") and ask(w, "total qty").startswith("53, from 4 ")
    f = {x["filename"]: x["id"] for x in w.get("files")["items"]}
    w.call("DELETE", f"files/{f['Stock Nov.csv']}")
    assert ask(w, "total qty").startswith("59, from 4 ")


def test_a_list_of_tomorrow_counts_today_and_a_later_one_is_a_plan(w):
    w.dg.upload(w.ws, [("Ageing.csv", dues("03-Jan-2027", "Asha Stores,5,0", "Balaji Traders,6,0"))])
    assert things(w) == {"Asha Stores": 5, "Balaji Traders": 6}
    w.dg.upload(w.ws, [("Ageing March.csv", dues("31-Mar-2027", "Asha Stores,8,0", "Balaji Traders,6,0"))])
    assert conflicts(w) == ["Conflicting totalDue for Asha Stores"]


def test_what_other_files_say_stays(w):
    w.dg.upload(w.ws, [("customers of the west.csv", b"customer_id,name,city\nW1,Asha Stores,Pune\nW2,Balaji Traders,Goa\n")])
    for day, rows in ((OCT, "W1,1500\nW2,20"), (NOV, "W2,30\nW3,40")):
        w.dg.upload(w.ws, [(f"Dues {day}.csv", f"Dues as on {day},\ncustomer_id,Total Due\n{rows}\n".encode())])
    assert things(w, "city")["Asha Stores"] == "Pune" and things(w) == {"Asha Stores": None, "Balaji Traders": 30, "W3": 40}
    assert not conflicts(w)
