"""Tables made from other tables: the steps, where each row comes from, when it runs and who may see it."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from dragdata.datagram import combine as X
from dragdata.datagram import db as T
from dragdata.datagram import sources as S

from .conftest import H

INVOICES = b"invoice_id,customer_id,amount,due\nI1,C1,\"1,000\",2026-01-05\nI2,c1 ,250.50,2026-02-05\nI3,C2,300,2026-02-09\nI4,C9,40,2026-03-01\n"
CUSTOMERS = b"customer_id,name,region,phone\nC1,Asha Traders,North,+91 98765 43210\nC2,Blue Mart,South,+91 98765 43211\nC3,Cora Foods,South,+91 98765 43212\n"
RECEIPTS = b"receipt_id,invoice,paid\nR1,I1,600\nR2,I1,400\nR3,I3,300\n"
INV, CUS, REC = {"file": "invoices.csv"}, {"file": "customers.csv"}, {"file": "receipts.csv"}
WITH_CUSTOMER = {"op": "join", "table": CUS, "on": [{"left": "customer_id", "right": "customer_id"}], "take": ["region"]}
BY_REGION = {"op": "group", "by": ["region"], "totals": [{"column": "total", "how": "sum", "of": "amount"}, {"column": "invoices", "how": "count"}]}


class Work:
    def __init__(self, dg):
        self.dg, self.ws = dg, dg.workspace()
        dg.upload(self.ws, [("invoices.csv", INVOICES), ("customers.csv", CUSTOMERS), ("receipts.csv", RECEIPTS)])

    def call(self, method, path, body=None, expect=200, client=None):
        r = (client or self.dg.client).request(method, f"/api/dg/workspaces/{self.ws}/{path}", json=body, headers=H)
        assert r.status_code == expect, r.text
        return r.json()

    def run(self):
        """Everything that is due, as the worker would."""
        done = 0
        while S.pull_one(self.dg.rt.engine, self.dg.rt.store, self.dg.settings):
            done += 1
            self.dg.drain()
        return done

    def look(self, *steps, table=INV, expect=200):
        return self.call("POST", "combined/preview", {"table": table, "steps": list(steps)}, expect)

    def make(self, *steps, name="Sales by region", table=INV, **kw):
        sid = self.call("POST", "combined", {"name": name, "config": {"table": table, "steps": list(steps)}, **kw})["id"]
        assert self.run() == 1
        return sid

    def last(self, sid):
        return next(s for s in self.call("GET", "sources")["items"] if s["id"] == sid)["runs"][0]

    def table(self, name, client=None):
        """The rows in use of a table, by name."""
        files = {f["id"] for f in self.call("GET", "files", client=client)["items"] if f["filename"] == f"{name}.csv" and f["status"] != "SUPERSEDED"}
        ds = next(d for d in self.call("GET", "datasets", client=client)["items"] if d["file_id"] in files)
        return ds, self.call("GET", f"datasets/{ds['id']}/rows", client=client)["items"]

    def objects(self, type_name, client=None):
        types = {t["name"]: t["id"] for t in self.call("GET", "ontology")["object_types"]}
        return self.call("GET", f"objects?type_id={types[type_name]}", client=client)["items"]


@pytest.fixture
def w(dg):
    dg.rt.worker.stop()  # so that a test decides when things run
    return Work(dg)


# --------------------------------------------------------------------------- the steps
def test_join_group_and_every_result_row_leads_to_its_source_rows(w):
    seen = w.look(WITH_CUSTOMER, BY_REGION)
    assert seen["rows"] == [["North", "1250.5", "2"], ["South", "300", "1"], ["", "40", "1"]]
    assert (seen["steps"][0]["matched"], seen["steps"][0]["unmatched"], seen["steps"][1]["groups"]) == (3, 1, 3)
    sid = w.make(WITH_CUSTOMER, BY_REGION)
    assert w.last(sid)["status"] == "loaded" and w.last(sid)["rows"] == 3
    ds, rows = w.table("Sales by region")
    north = next(r for r in rows if r["data"]["region"] == "North")
    found = w.call("GET", f"records/{north['id']}/origins")
    assert found["by"] == "Sales by region" and found["total"] == 3 and found["gone"] == 0
    assert sorted((i["file"], i["row_number"]) for i in found["items"]) == [("customers.csv", 1), ("invoices.csv", 1), ("invoices.csv", 2)]
    assert w.call("GET", f"records/{found['items'][0]['record_id']}/origins") == {"by": None, "items": [], "total": 0}
    w.call("GET", "records/nothing/origins", expect=404)


def test_nobody_chooses_the_key_of_a_combined_table(w):
    """Its rows are known by what they are combined by, so the choice would have no effect."""
    w.make(WITH_CUSTOMER, BY_REGION)
    t = next(t for t in w.call("GET", "ontology")["object_types"] if t["key_property"] is None)
    assert "is combined from other tables" in w.call("PATCH", f"ontology/types/{t['id']}", {"key_property": "total"}, 409)["detail"]


def test_a_join_that_would_count_an_amount_twice_stops_unless_it_is_allowed(w):
    j = {"op": "join", "table": REC, "on": [{"left": "invoice_id", "right": "invoice"}], "take": ["paid"]}
    assert "Step 1: 1 row meets several rows of receipts.csv" in w.look(j, expect=422)["detail"]
    seen = w.look({**j, "several": True})
    assert (seen["before"], seen["after"], seen["steps"][0]["several"]) == (4, 5, 1)


def test_rows_with_and_without_a_match(w):
    j = {"op": "join", "table": REC, "on": [{"left": "invoice_id", "right": "invoice"}]}
    assert [r[0] for r in w.look({**j, "keep": "matched"})["rows"]] == ["I1", "I3"]  # asked only, so no row is repeated
    seen = w.look({**j, "keep": "unmatched"})
    assert [r[0] for r in seen["rows"]] == ["I2", "I4"] and seen["steps"][0]["left_out"] == 2


def test_names_that_are_taken_need_a_prefix(w):
    j = {**WITH_CUSTOMER, "take": ["customer_id", "name"]}
    assert "already a column 'customer_id'" in w.look(j, expect=422)["detail"]
    assert [c["name"] for c in w.look({**j, "prefix": "buyer "})["columns"]][-2:] == ["buyer customer_id", "buyer name"]


def test_append_puts_rows_below_and_goes_by_name(w):
    w.dg.upload(w.ws, [("invoices march.csv", b"Invoice_ID,amount,note\nI9,75,late\n")])
    seen = w.look({"op": "append", "table": {"file": "invoices march.csv"}}, {"op": "group", "by": [], "totals": [
        {"column": "sum", "how": "sum", "of": "amount"}, {"column": "average", "how": "average", "of": "amount"},
        {"column": "first", "how": "smallest", "of": "due"}, {"column": "last", "how": "largest", "of": "due"},
        {"column": "customers", "how": "different", "of": "customer_id"}, {"column": "notes", "how": "count", "of": "note"}]})
    assert seen["steps"][0]["rows"] == 5 and seen["rows"] == [["1665.5", "333.1", "2026-01-05", "2026-03-01", "3", "1"]]


def test_dates_and_numbers_meet_however_they_were_written(w):
    w.dg.upload(w.ws, [("days.csv", b"day,rate\n13/01/2026,18%\n05/02/2026,5%\n09/02/2026,12%\n")])
    seen = w.look({"op": "join", "table": {"file": "days.csv"}, "on": [{"left": "due", "right": "day"}], "take": ["rate"], "keep": "matched"},
                  {"op": "calculate", "column": "tax", "formula": "amount * rate"})
    assert [(r[0], r[-2], r[-1]) for r in seen["rows"]] == [("I2", "0.05", "12.525"), ("I3", "0.12", "36")]


@pytest.mark.parametrize("steps, why", [
    ([{**WITH_CUSTOMER, "take": ["town"]}], "Step 1: customers.csv has no column 'town'"),
    ([{**WITH_CUSTOMER, "table": {"file": "gone.csv"}}], "Step 1: There is no table gone.csv"),
    ([{"op": "keep", "formula": "amount > 0"}, {"op": "drop", "columns": ["region"]}], "Step 2: There is no column 'region'"),
    ([{"op": "group", "by": ["due"], "totals": [{"column": "x", "how": "sum", "of": "customer_id"}]}], "customer_id does not hold numbers"),
    ([{"op": "group", "by": ["due"], "totals": [{"column": "Due", "how": "count"}]}], "the same name")])
def test_what_cannot_be_done_says_which_step(w, steps, why):
    assert why in w.look(*steps, expect=422)["detail"]


@pytest.mark.parametrize("step", [
    {**WITH_CUSTOMER, "take": []}, {**WITH_CUSTOMER, "keep": "unmatched"}, {**WITH_CUSTOMER, "on": []},
    {"op": "group", "by": ["a"], "totals": [{"column": "x", "how": "sum"}]}, {"op": "sql", "text": "select 1"}])
def test_definitions_that_make_no_sense(step):
    with pytest.raises(ValidationError):
        X.Tables.model_validate({"table": INV, "steps": [step]})


# --------------------------------------------------------------------------- the graph
def test_what_is_only_passed_on_is_no_second_source(w):
    w.make({**WITH_CUSTOMER, "take": ["name", "region"], "prefix": "customer_"}, {"op": "calculate", "column": "large", "formula": "amount > 260"}, name="Invoice view")
    i1 = next(o for o in w.objects("Invoice") if o["key"] == "i1")
    got = w.call("GET", f"objects/{i1['id']}")["object"]
    assert got["properties"]["large"] is True and got["properties"]["amount"] == 1000
    chains = w.call("GET", f"objects/{i1['id']}/lineage")["chains"]
    assert {c["property"]: c["file"]["filename"] for c in chains if c["property"] in ("amount", "large")} == {"amount": "invoices.csv", "large": "Invoice view.csv"}
    # A new name in the customers file is no disagreement with the copy in the older result.
    w.dg.upload(w.ws, [("customers.csv", CUSTOMERS.replace(b"Asha Traders", b"Asha Stores"))])
    assert not [r["title"] for r in w.call("GET", "reviews")["items"] if "name" in r["title"] or "region" in r["title"]]


# --------------------------------------------------------------------------- when it runs
def test_it_follows_the_tables_it_reads(w):
    sid = w.make(WITH_CUSTOMER, BY_REGION)
    assert w.run() == 0
    w.dg.upload(w.ws, [("receipts.csv", RECEIPTS + b"R4,I4,40\n")])
    assert w.run() == 0  # it does not read that one
    w.dg.upload(w.ws, [("customers.csv", CUSTOMERS + b"C9,Dev & Co,North,\n")])
    assert w.run() == 1 and w.last(sid)["status"] == "loaded"
    assert {r["data"]["region"]: r["data"]["total"] for r in w.table("Sales by region")[1]} == {"North": "1290.5", "South": "300"}


def test_origins_stay_right_when_the_result_is_the_same(w):
    sid = w.make(WITH_CUSTOMER, BY_REGION)
    w.dg.upload(w.ws, [("customers.csv", CUSTOMERS.replace(b"Asha Traders", b"Asha Stores"))])
    assert w.run() == 1 and w.last(sid)["message"] == "The result is the same as last time"
    north = next(r for r in w.table("Sales by region")[1] if r["data"]["region"] == "North")
    found = w.call("GET", f"records/{north['id']}/origins")
    assert found["gone"] == 0 and "Asha Stores" in [i["data"].get("name") for i in found["items"]]


def test_one_can_read_the_result_of_another_but_not_its_own(w):
    first = w.make(WITH_CUSTOMER, name="With region")
    second = w.make(BY_REGION, name="Totals", table={"file": "With region.csv"})
    w.dg.upload(w.ws, [("invoices.csv", INVOICES + b"I5,C2,700,2026-03-02\n")])
    assert w.run() == 2 and w.last(first)["status"] == w.last(second)["status"] == "loaded"
    south = next(r for r in w.table("Totals")[1] if r["data"]["region"] == "South")
    assert south["data"]["total"] == "1000"
    item = w.call("GET", f"records/{south['id']}/origins")["items"][0]
    assert item["combined"] and w.call("GET", f"records/{item['record_id']}/origins")["by"] == "With region"
    loop = {"config": {"table": {"file": "Totals.csv"}, "steps": [{"op": "tidy"}]}}
    assert "need its own result" in w.call("PUT", f"combined/{first}", loop, expect=422)["detail"]
    assert "already a file" in w.call("POST", "combined", {**loop, "name": "receipts"}, expect=422)["detail"]


def test_it_waits_while_a_table_is_being_loaded(w):
    sid = w.make(WITH_CUSTOMER, BY_REGION)
    w.dg.upload(w.ws, [("invoices.csv", INVOICES + b"I5,C2,700,2026-03-02\n")], drain=False)
    w.call("POST", f"sources/{sid}/pull", {})
    assert w.run() == 0 and w.last(sid)["status"] == "loaded"  # no failure is written down
    with w.dg.rt.engine.begin() as conn:
        due = conn.execute(T.data_sources.select()).mappings().one()["next_run_at"]
        assert T.now() < T.aware(due) < T.now() + timedelta(seconds=11)
    w.dg.drain()
    assert w.run() == 1


def test_a_bad_result_is_held_and_a_missing_table_keeps_the_old_one(w):
    sid = w.make({"op": "keep", "formula": "amount > 0"}, {"op": "rename", "column": "amount", "to": "sum"}, name="Open")
    w.dg.upload(w.ws, [("invoices.csv", INVOICES.splitlines(keepends=True)[0] + b"I1,C1,5,2026-01-05\n")])
    w.run()
    assert w.last(sid)["status"] == "held" and len(w.table("Open")[1]) == 4
    fid = next(f["id"] for f in w.call("GET", "files")["items"] if f["filename"] == "invoices.csv" and f["status"] == "COMPLETED")
    w.call("DELETE", f"files/{fid}")
    w.run()
    assert w.last(sid)["message"] == "There is no table invoices.csv" and len(w.table("Open")[1]) == 4


def test_changing_the_steps_is_not_held(w):
    sid = w.make({"op": "tidy"}, name="Open")
    w.call("PUT", f"combined/{sid}", {"config": {"table": INV, "steps": [{"op": "keep", "formula": "amount > 900"}, {"op": "drop", "columns": ["due"]}]}})
    assert w.run() == 1 and w.last(sid)["status"] == "loaded" and len(w.table("Open")[1]) == 1


# --------------------------------------------------------------------------- who may see it
def viewer(w):
    c = w.dg.new_user("viewer@example.com")
    w.call("POST", "members", {"email": "viewer@example.com", "role": "viewer"})
    return c


def hide(w, type_name, prop, to="owner"):
    tid = next(t["id"] for t in w.call("GET", "ontology")["object_types"] if t["name"] == type_name)
    w.call("PUT", f"ontology/types/{tid}/visibility", {"property": prop, "visible_to": to})


def test_only_an_owner_defines_them(w):
    c = viewer(w)
    w.call("GET", "combined", expect=403, client=c)
    w.call("POST", "combined/preview", {"table": INV, "steps": [{"op": "tidy"}]}, expect=403, client=c)


def test_a_hidden_property_stays_hidden_under_another_name(w):
    hide(w, "Customer", "phone")
    c = viewer(w)
    steps = [{**WITH_CUSTOMER, "take": ["region", "phone"]}, {"op": "calculate", "column": "call", "formula": 'concat(phone, "!")'}, {"op": "drop", "columns": ["phone"]}]
    assert w.look(*steps)["hidden"] == ["call"]
    w.make(*steps, name="Calls")
    _, rows = w.table("Calls", client=c)
    assert all("call" not in r["data"] and "region" in r["data"] for r in rows)
    i1 = next(o for o in w.objects("Invoice", client=c) if o["key"] == "i1")
    assert "98765" not in str(w.call("GET", f"objects/{i1['id']}", client=c)) and "98765" in str(w.call("GET", f"objects/{i1['id']}"))
    origins = w.call("GET", f"records/{rows[0]['id']}/origins", client=c)
    assert origins["total"] == 2 and "98765" not in str(origins)


def test_months_that_are_hidden_stay_hidden_in_a_combined_table(w):
    w.dg.upload(w.ws, [("plan.csv", b"plan_id,apr,may,jun\nP1,111222,333444,555666\nP2,111223,333445,555667\n")])
    steps = [{"op": "calculate", "column": f"{m}-26", "formula": f"{m.lower()} * 1"} for m in ("Apr", "May", "Jun")]
    for m in ("apr", "may", "jun"):
        hide(w, "Plan", m)
    c = viewer(w)
    w.make(*steps, {"op": "drop", "columns": ["apr", "may", "jun"]}, name="Goals", table={"file": "plan.csv"})
    _, rows = w.table("Goals", client=c)
    assert len(rows) == 2 and "111222" not in str(rows) and "111222" in str(w.table("Goals")[1])


def test_hiding_it_later_covers_the_result_and_what_was_made_from_that(w):
    w.make({**WITH_CUSTOMER, "take": ["region", "phone"]}, {"op": "calculate", "column": "call", "formula": 'concat(phone, "!")'}, {"op": "drop", "columns": ["phone"]}, name="Calls")
    w.make({"op": "calculate", "column": "again", "formula": 'concat(call, "?")'}, {"op": "drop", "columns": ["call"]}, name="Calls again", table={"file": "Calls.csv"})
    c = viewer(w)
    assert "98765" in str(w.table("Calls again", client=c)[1])
    hide(w, "Customer", "phone")
    for name in ("Calls", "Calls again"):
        assert "98765" not in str(w.table(name, client=c)[1])


def test_a_condition_on_a_hidden_property_covers_every_column(w):
    hide(w, "Customer", "phone")
    c = viewer(w)
    w.make({**WITH_CUSTOMER, "take": ["phone"]}, {"op": "keep", "formula": 'phone = "+91 98765 43211"'}, {"op": "drop", "columns": ["phone"]}, name="Chosen people")
    ds, rows = w.table("Chosen people", client=c)
    assert rows and all(r["data"] == {} for r in rows)
    w.call("GET", f"records/{rows[0]['id']}/origins", expect=403, client=c)
    # Neither a key nor a link gives away whose row it is.
    maps = w.call("GET", f"datasets/{ds['id']}")["mappings"]
    assert {m["kind"] for m in maps} == {"property"}
    around = w.call("GET", "graph/neighbors/" + rows[0]["object_id"], client=c)
    assert not {n["key"] for n in around["nodes"]} & {"i3", "c2"}


def test_a_hidden_column_that_named_the_rows_no_longer_does(w):
    w.make({"op": "group", "by": ["phone"], "totals": [{"column": "people", "how": "count"}]}, name="Phones", table=CUS)
    c = viewer(w)
    assert "98765" in str(w.objects("Phone", client=c))
    hide(w, "Customer", "phone")
    assert w.run() == 1  # the rows are the same, and are loaded again all the same
    assert "98765" not in str(w.objects("Phone", client=c))


def test_cashflow_gets_no_hidden_column(w):
    hide(w, "Customer", "phone")
    sid = w.make({**WITH_CUSTOMER, "take": ["phone"]}, name="For CashFlow")
    feed = {"record_type": "invoice", "mapping": {"invoice_number": "invoice_id", "customer": "phone", "invoice_amount": "amount", "due_date": "due"}}
    fields = {"record_type": "invoice", "mapping": {"invoice_number": "invoice_id", "customer": "customer_id", "invoice_amount": "amount", "due_date": "due"}}
    assert "hidden from some people" in w.call("PUT", f"sources/{sid}/cashflow", feed, expect=422)["detail"]
    w.call("PUT", f"sources/{sid}/cashflow", fields)


FEED = {"record_type": "invoice", "mapping": {"invoice_number": "invoice_id", "customer": "phone", "invoice_amount": "amount", "due_date": "due"}}


def _cashflow(w, needle):
    with w.dg.rt.engine.connect() as conn:
        return needle in str(conn.execute(sa.select(T.cashflow_records.c.attributes)).all())


def test_hiding_a_property_later_takes_its_copies_out_of_cashflow(w):
    sid = w.make({**WITH_CUSTOMER, "take": ["phone"]}, name="For CashFlow")
    w.call("PUT", f"sources/{sid}/cashflow", FEED)
    assert _cashflow(w, "98765")
    hide(w, "Customer", "phone")
    assert not _cashflow(w, "98765")  # at once, before anything runs
    w.run()
    assert w.last(sid)["status"] == "held" and not _cashflow(w, "98765")
    hide(w, "Customer", "phone", to="viewer")
    w.run()
    assert _cashflow(w, "98765")


def test_a_property_hidden_while_a_run_is_under_way_does_not_reach_cashflow(w, monkeypatch):
    sid = w.make({**WITH_CUSTOMER, "take": ["phone"]}, name="For CashFlow")
    w.call("PUT", f"sources/{sid}/cashflow", FEED)
    register = S._register

    def late(conn, settings, src, *args):
        out = register(conn, settings, src, *args)
        customer = conn.execute(sa.select(T.object_types.c.id).where(T.object_types.c.name == "Customer")).scalar()
        conn.execute(T.property_visibility.insert().values(id="vis_late", workspace_id=w.ws, object_type_id=customer, property="phone",
                                                           visible_to="owner", created_at=T.now()))
        return out
    monkeypatch.setattr(S, "_register", late)
    w.dg.upload(w.ws, [("customers.csv", CUSTOMERS.replace(b"98765", b"55555"))])
    w.run()
    assert "hidden from some people" in w.last(sid)["message"] and not _cashflow(w, "55555")


def test_a_count_of_rows_chosen_by_something_hidden_is_hidden_too(w):
    """Also when the count is made by a second table, which reads no hidden column itself."""
    hide(w, "Customer", "phone")
    w.make({**WITH_CUSTOMER, "take": ["phone"]}, {"op": "keep", "formula": 'phone = "+91 98765 43211"'}, {"op": "drop", "columns": ["phone"]}, name="Chosen people")
    chosen = {"file": "Chosen people.csv"}
    count = {"op": "group", "by": [], "totals": [{"column": "people", "how": "count"}]}
    assert w.look(count, table=chosen)["hidden"] == ["people"]
    assert w.look({"op": "append", "table": chosen}, count)["hidden"] == ["people"]
    joined = {"op": "join", "table": chosen, "on": [{"left": "invoice_id", "right": "invoice_id"}], "take": ["amount"], "prefix": "chosen "}
    assert w.look(joined)["hidden"] == ["chosen amount"]  # every invoice is still there, so nothing else tells
    assert set(w.look({**joined, "keep": "matched"})["hidden"]) >= {"invoice_id", "chosen amount"}


def test_equal_rows_from_another_property_follow_that_property(w):
    w.dg.upload(w.ws, [("bills.csv", b"bill_id,amount,paid\nB1,10,10\nB2,20,20\n")])
    def steps(of):
        return [{"op": "calculate", "column": "billed", "formula": of}, {"op": "drop", "columns": ["amount", "paid"]}]
    sid = w.make(*steps("amount"), name="Billed", table={"file": "bills.csv"})
    w.call("PUT", f"combined/{sid}", {"name": "Billed", "config": {"table": {"file": "bills.csv"}, "steps": steps("paid")}})
    w.run()
    w.call("DELETE", f"sources/{sid}")
    c = viewer(w)
    assert any(o["properties"].get("billed") for o in w.objects("Bill", client=c))
    hide(w, "Bill", "paid")
    assert not any(o["properties"].get("billed") for o in w.objects("Bill", client=c))


def test_a_title_worked_out_from_something_hidden_goes_at_once(w):
    w.make({**WITH_CUSTOMER, "take": ["phone"]}, {"op": "calculate", "column": "call", "formula": 'concat(phone, "!")'}, {"op": "drop", "columns": ["phone"]}, name="Calls")
    tid = next(t["id"] for t in w.call("GET", "ontology")["object_types"] if t["name"] == "Invoice")
    w.call("PATCH", f"ontology/types/{tid}", {"title_property": "call"})
    c = viewer(w)
    assert "98765" in str([o["title"] for o in w.objects("Invoice", client=c)])
    hide(w, "Customer", "phone")
    assert "98765" not in str(w.objects("Invoice", client=c))
    w.run()
    w.dg.upload(w.ws, [("invoices.csv", INVOICES.replace(b"300", b"301"))])
    w.run()
    assert "98765" not in str(w.objects("Invoice", client=c))


def test_a_join_whose_rows_lead_back_to_too_many_is_refused(w, monkeypatch):
    monkeypatch.setattr(X, "MAX_SPREAD", 6)
    ask = {"op": "join", "table": CUS, "on": [{"left": "customer_id", "right": "customer_id"}], "take": [], "keep": "matched"}
    w.look(ask)
    assert "Too many rows meet too many others" in w.look({"op": "join", "table": INV, "on": [{"left": "customer_id", "right": "customer_id"}], "take": [], "keep": "matched"}, expect=422)["detail"]


def test_a_new_result_that_never_loads_leaves_the_old_one_its_source_rows(w):
    w.make(WITH_CUSTOMER, name="Wide")
    _, rows = w.table("Wide")
    w.dg.upload(w.ws, [("invoices.csv", INVOICES + b"I5,C1,5,2026-04-01\n")])
    assert S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings)
    queued = next(f["id"] for f in w.call("GET", "files")["items"] if f["filename"] == "Wide.csv" and f["status"] == "QUEUED")
    w.call("POST", f"files/{queued}/cancel")
    assert w.call("GET", f"records/{rows[0]['id']}/origins")["total"] == 2


def test_an_owners_yes_survives_a_run_that_had_to_wait(w, monkeypatch):
    sid = w.make(WITH_CUSTOMER, name="Wide")
    with w.dg.rt.engine.begin() as conn:
        S.pull_now(conn, w.ws, sid, accept_changes=True)

    def wait(engine, *args):
        with engine.begin() as conn:
            X.changed(conn, w.ws, "invoices.csv")
        raise X.NotYet
    monkeypatch.setattr(X, "obtain", wait)
    assert S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings) is None
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.data_sources.c.accept_changes).where(T.data_sources.c.id == sid)).scalar()


def test_rows_chosen_by_something_hidden_are_not_mixed_with_others(w):
    hide(w, "Customer", "phone")
    sid = w.make({**WITH_CUSTOMER, "take": ["phone"]}, {"op": "keep", "formula": 'phone = "+91 98765 43211"'}, name="Invoice")
    assert w.last(sid)["status"] == "failed" and "under another name" in w.last(sid)["message"]


def test_rows_of_a_new_kind_get_a_type_of_their_own(w):
    for name, by in (("Region totals", "region"), ("City totals", "name")):
        w.make({**WITH_CUSTOMER, "take": [by]}, {"op": "group", "by": [by], "totals": [{"column": "rows", "how": "count"}]}, name=name)
    types = {t["name"] for t in w.call("GET", "ontology")["object_types"]}
    assert {"RegionTotal", "CityTotal"} <= types and "Total" not in types
    # The first text names a row that has no key.
    assert not any(o["title"].startswith("row:") for t in ("RegionTotal", "CityTotal") for o in w.objects(t) if o["properties"].get("region") or o["properties"].get("name"))


def test_totals_for_each_customer_belong_to_the_customers(w):
    before = len(w.objects("Customer"))
    w.make({"op": "group", "by": ["customer_id"], "totals": [{"column": "billed", "how": "sum", "of": "amount"}]}, name="Billed per customer")
    now = w.objects("Customer")
    assert len(now) == before and any(o["properties"].get("billed") for o in now)


def test_deleting_or_replacing_a_file_names_the_tables_that_use_it(w):
    w.make(WITH_CUSTOMER, BY_REGION)
    w.make({"op": "keep", "formula": "total > 1000"}, name="Best", table={"file": "Sales by region.csv"})
    file = {f["filename"]: f["id"] for f in w.call("GET", "files")["items"]}
    same = {"sec-fetch-site": "same-origin", **H}
    for name, uses in (("customers.csv", ["Best", "Sales by region"]), ("Sales by region.csv", ["Best"]), ("receipts.csv", [])):
        assert w.dg.client.get(f"/api/dg/workspaces/{w.ws}/files/{file[name]}/impact", headers=same).json()["combined"] == uses
    r = w.dg.client.post(f"/api/dg/workspaces/{w.ws}/uploads/preview?filename=customers.csv", content=CUSTOMERS + b"C4,Dev,East,1\n", headers=H)
    assert r.json()["combined"] == ["Best", "Sales by region"]
