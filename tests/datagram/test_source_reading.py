"""Cleaning steps on a source, and pulls that read only what changed."""
from __future__ import annotations

import csv
import io
from datetime import timedelta

import pytest
from pydantic import TypeAdapter

from dragdata.datagram import cleaning as C
from dragdata.datagram import db as T
from dragdata.datagram import source_reading as R
from dragdata.datagram import sources as S

from .test_sources import WEB, Work, erp  # noqa: F401  (a fixture)

STEPS = TypeAdapter(list[C.Step])


def run(text: str, *steps: dict, key: str = "") -> C.Cleaned:
    lines = list(csv.reader(io.StringIO(text.strip())))
    rows = [dict(zip(lines[0], x)) for x in lines[1:]]
    return C.clean(lines[0], rows, STEPS.validate_python(list(steps)), C.kinds_of(lines[0], rows), key)


def table(done: C.Cleaned) -> list[list[str]]:
    return [done.columns, *([r.get(c, "") for c in done.columns] for r in done.rows)]


DATA = """
id,city,amount,due,status
1,  Bombay ,"1,25,000",13/01/2026,open
2,Pune,abc,02/02/2026,paid
3,mumbai,300,,open
4,,40,05/03/2026,open
"""


def test_each_step():
    assert table(run("a,b\n x  y ,1", {"op": "tidy"})) == [["a", "b"], ["x y", "1"]]
    assert table(run("a,b\n x,1", {"op": "rename", "column": "a", "to": "c"}, {"op": "drop", "columns": ["b"]})) == [["c"], [" x"]]
    assert table(run("a\nBombay\npune\nMUMBAI ", {"op": "replace", "column": "a", "changes": {"bombay": "Mumbai", "mumbai": "Mumbai"}}))[1:] \
        == [["Mumbai"], ["pune"], ["Mumbai"]]
    assert table(run("a,b\n,1\nx,2", {"op": "replace", "column": "a", "changes": {"": "none"}}))[1:] == [["none", "1"], ["x", "2"]]
    assert table(run("a,b\n,1\nn/a,2\nx,3", {"op": "fill", "column": "a", "value": "none"}))[1:] == [["none", "1"], ["none", "2"], ["x", "3"]]
    done = run("a,b\nx,1\nX,2\ny,3", {"op": "unique", "columns": ["a"]})
    assert table(done)[1:] == [["x", "1"], ["y", "3"]] and done.said() == "The cleaning steps left out 1 row"


def test_formulas_read_cells_as_the_column_was_judged():
    done = run(DATA, {"op": "tidy"}, {"op": "calculate", "column": "half", "formula": "number(amount) / 2"},
               {"op": "keep", "formula": 'status = "open"'}, {"op": "calculate", "column": "month", "formula": "month(due)"})
    assert [(r["id"], r["city"], r["half"], r["month"]) for r in done.rows] == [("1", "Bombay", "62500", "2026-01"), ("3", "mumbai", "150", ""), ("4", "", "20", "2026-03")]


def test_what_cannot_be_read_is_counted_and_left_out():
    text = "id,amount\n" + "\n".join(f"{i},{i}" for i in range(1, 40)) + "\n40,abc"
    done = run(text, {"op": "keep", "formula": "amount > 0"})
    assert len(done.rows) == 39 and done.notes == [{"changed": 0, "left_out": 1, "unread": 1}]
    assert done.said() == "The cleaning steps left out 1 row. 1 cell could not be read by a formula" and "abc" not in done.said()


def test_a_calculated_column_is_used_by_later_steps():
    done = run("id,amount\n1,10\n2,30", {"op": "calculate", "column": "double", "formula": "amount * 2"}, {"op": "keep", "formula": "double > 25"})
    assert table(done) == [["id", "amount", "double"], ["2", "30", "60"]]


def test_text_functions():
    done = run("a\n\"Pune,  India\"", {"op": "calculate", "column": "city", "formula": 'part(a, ",", 1)'},
               {"op": "calculate", "column": "land", "formula": 'upper(part(a, ",", 2))'}, {"op": "calculate", "column": "none", "formula": 'part(a, ",", 3)'},
               {"op": "calculate", "column": "b", "formula": 'replace(trim(a), ", ", "/")'}, {"op": "calculate", "column": "n", "formula": 'number("1,250") + 1'})
    assert table(done)[1] == ["Pune,  India", "Pune", "INDIA", "", "Pune/India", "1251"]


@pytest.mark.parametrize("step, why", [
    ({"op": "keep", "formula": "amount"}, "Step 1: It must give yes or no"),
    ({"op": "keep", "formula": "nothing > 1"}, "Step 1: .*nothing"),
    ({"op": "keep", "formula": "due < today()"}, "out of date"),
    ({"op": "drop", "columns": ["x"]}, "no column 'x'"),
    ({"op": "drop", "columns": ["id", "city", "amount", "due", "status"]}, "leave no column"),
    ({"op": "rename", "column": "city", "to": "ID"}, "already a column 'id'"),
    ({"op": "calculate", "column": "City", "formula": "1"}, "already a column 'city'")])
def test_steps_that_cannot_run_say_which(step, why):
    with pytest.raises(C.CleaningError, match=why):
        run(DATA, step)


@pytest.mark.parametrize("step", [
    {"op": "drop", "columns": ["id"]}, {"op": "rename", "column": "id", "to": "x"}, {"op": "calculate", "column": "id", "formula": "1"},
    {"op": "fill", "column": "id", "value": "x"}, {"op": "tidy", "columns": ["id"]}, {"op": "unique", "columns": ["city"]}])
def test_the_key_stays_as_it_is(step):
    with pytest.raises(C.CleaningError):
        run(DATA, step, key="id")


# --------------------------------------------------------------------------- a source with steps
@pytest.fixture
def w(dg):
    return Work(dg)


V1 = b"invoice_id,customer_id,amount,status\nI1,C1,10,open\nI2,C1,20,void\nI3,C2,30,open\nI4,C2,40,void\nI5,C3,5,void\n"
OPEN = {"steps": [{"op": "keep", "formula": 'status = "open"'}, {"op": "drop", "columns": ["status"]}]}


def test_steps_are_tried_saved_and_used(w, monkeypatch):
    sid = w.add()
    w.pull(V1)
    monkeypatch.setattr(S, "read", lambda c, secret, settings: (V1, "csv"))
    seen = w.call("POST", f"sources/{sid}/reading/preview", OPEN)
    assert (seen["before"], seen["after"], seen["result"]["columns"]) == (5, 2, ["invoice_id", "customer_id", "amount"])
    assert seen["steps"][0]["left_out"] == 3 and seen["changed_by"] == seen["keys"] == [] and w.source(sid)["reading"] is None
    w.call("PUT", f"sources/{sid}/reading", OPEN)
    assert w.pull(V1) == sid  # fewer rows and columns than before are what the owner asked for
    run = w.last(sid)
    assert (run["status"], run["rows"], run["message"]) == ("loaded", 2, "The cleaning steps left out 3 rows") and w.keys() == {"i1", "i3", "c1", "c2"}
    assert w.again(sid, V1)["message"] == "Nothing has changed since the last pull. The cleaning steps left out 3 rows"
    assert w.source(sid)["reading"]["steps"][0]["formula"] == 'status = "open"'
    w.call("PUT", f"sources/{sid}/reading", {"steps": []})
    assert w.pull(V1) == sid and w.source(sid)["reading"] is None and "i2" in w.keys()


def test_a_json_file_becomes_a_csv_that_replaces_it(w, monkeypatch):
    rows = b'[{"invoice_id": "I1", "paid": true, "amount": 1.5}, {"invoice_id": "I2", "paid": false, "amount": null}]'
    sid = w.add()
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, lambda *a: (rows, "json"))
    w.dg.drain()
    monkeypatch.setattr(S, "read", lambda *a: (rows, "json"))
    w.call("PUT", f"sources/{sid}/reading", {"steps": [{"op": "keep", "formula": "paid"}]})
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings)
    w.dg.drain()
    assert [(f["filename"], f["status"]) for f in w.call("GET", "files")["items"]] == [("Invoices.csv", "COMPLETED"), ("Invoices.json", "SUPERSEDED")]
    assert w.keys() == {"i1"}


def test_refusals(w, monkeypatch):
    sid = w.add()
    monkeypatch.setattr(S, "read", lambda *a: (V1, "csv"))
    path = f"sources/{sid}/reading"
    assert "Step 1" in w.call("PUT", path, {"steps": [{"op": "keep", "formula": "nope = 1"}]}, 422)["detail"]
    assert "always read whole" in w.call("PUT", path, {"changed_by": "amount", "key": "invoice_id"}, 422)["detail"]
    w.call("PUT", path, {"key": "invoice_id"}, 422)
    w.call("PUT", path, {"steps": [{"op": "run", "code": "x"}]}, 422)
    w.dg.new_user("ed@example.com")
    w.call("POST", "members", {"email": "ed@example.com", "role": "editor"})
    editor = w.dg.login("ed@example.com", client=type(w.dg.client)(w.dg.app))
    w.call("PUT", path, OPEN, 403, editor)
    w.call("POST", f"{path}/preview", OPEN, 403, editor)
    Work(w.dg).call("PUT", path, OPEN, 404)
    monkeypatch.setattr(S, "read", lambda *a: (_ for _ in ()).throw(S.SourceError("The address answered 500")))
    assert w.call("PUT", path, OPEN, 422)["detail"] == "The address answered 500"


def test_a_step_whose_column_is_gone_keeps_the_earlier_data(w, monkeypatch):
    sid = w.add()
    monkeypatch.setattr(S, "read", lambda *a: (V1, "csv"))
    w.call("PUT", f"sources/{sid}/reading", OPEN)
    w.pull(V1)
    run = w.again(sid, b"invoice_id,amount\nI1,10\n")
    assert run["status"] == "failed" and run["message"].startswith("Step 1:") and "i3" in w.keys()


# --------------------------------------------------------------------------- only what changed
class Erp(Work):
    """A table of 40 invoices, each changed at a known time, read through the real SQL."""

    def __init__(self, dg, db, monkeypatch):
        super().__init__(dg)
        self.db, self.read = db, []
        db.execute("""CREATE TABLE erp.inv (invoice_id text, customer_id text, amount numeric, status text, changed timestamptz, seq int);
            INSERT INTO erp.inv SELECT 'I' || n, 'C' || n % 3, n, 'open', now() - interval '30 days', n FROM generate_series(1, 40) n""")
        self.sid = self.add(config={"kind": "postgres", "host": "db.example.com", "database": "erp", "user": "reader", "schema": "erp",
                                    "table": "inv", "columns": ["invoice_id", "customer_id", "amount", "status"]})
        real = R.read_changes

        def spy(c, password, settings, reading, since):
            got = real(c, password, settings, reading, since)
            self.read.append(None if since is None else len(got.rows))
            return got
        monkeypatch.setattr(R, "read_changes", spy)

    def save(self, **kw):
        self.call("PUT", f"sources/{self.sid}/reading", {"changed_by": "changed", "key": "invoice_id", **kw})
        return self.now()

    def now(self, **kw):
        self.read.clear()
        self.call("POST", f"sources/{self.sid}/pull", kw) if kw or self.source(self.sid)["runs"] else None
        S.pull_one(self.dg.rt.engine, self.dg.rt.store, self.dg.settings)
        self.dg.drain()
        return self.last(self.sid)

    def file(self):
        f = next(f for f in self.call("GET", "files")["items"] if f["status"] == "COMPLETED")
        with self.dg.rt.engine.connect() as conn:
            key = conn.execute(T.files.select().where(T.files.c.id == f["id"])).mappings().one()["storage_key"]
        return {r["invoice_id"]: r for r in csv.DictReader(io.StringIO(self.dg.rt.store.read(key, 10**7).decode()))}


@pytest.fixture
def e(dg, erp, monkeypatch):  # noqa: F811
    return Erp(dg, erp, monkeypatch)


def test_changed_new_and_deleted_rows(e):
    seen = e.call("POST", f"sources/{e.sid}/reading/preview", {})
    assert seen["changed_by"] == ["amount", "changed", "seq"] and seen["keys"] == ["invoice_id", "amount"]
    assert e.save()["rows"] == 40 and e.read == [None]
    run = e.now()
    assert e.read == [0] or e.read == [40]  # rows as old as the mark itself are read twice
    e.db.execute("""UPDATE erp.inv SET amount = 999, changed = now() WHERE invoice_id = 'I7';
        INSERT INTO erp.inv VALUES ('I41', 'C9', 41, 'open', now(), 41); DELETE FROM erp.inv WHERE invoice_id = 'I1'""")
    e.now()
    run = e.now()
    e.db.execute("UPDATE erp.inv SET status = 'paid', changed = now() WHERE invoice_id = 'I8'; DELETE FROM erp.inv WHERE invoice_id = 'I2'")
    run = e.now()
    assert e.read == [3] and run["status"] == "loaded" and run["rows"] == 39
    assert run["message"] == "Read 3 rows that may have changed, of 39. 1 row is no longer in the source"
    file = e.file()
    assert file["I7"]["amount"] == "999" and file["I8"]["status"] == "paid" and "I41" in file and not {"I1", "I2"} & file.keys()
    assert "i8" in e.keys() and "i2" not in e.keys()
    assert e.now()["status"] == "unchanged" and e.read == [3]


def test_steps_apply_to_the_changed_rows(e):
    e.save(steps=[{"op": "keep", "formula": 'status = "open"'}, {"op": "calculate", "column": "gst", "formula": "amount * 0.18"}])
    e.db.execute("UPDATE erp.inv SET status = 'void', changed = now() WHERE invoice_id = 'I3'; "
                 "UPDATE erp.inv SET amount = 100, changed = now() WHERE invoice_id = 'I4'")
    run = e.now()
    file = e.file()
    assert run["rows"] == 39 and "I3" not in file and file["I4"]["gst"] == "18" and file["I5"]["gst"] == "0.9"
    e.db.execute("UPDATE erp.inv SET status = 'open', changed = now() WHERE invoice_id = 'I3'")
    assert e.now()["rows"] == 40 and "I3" in e.file() and e.read[0] is not None


def test_a_column_with_a_percent_sign(e):
    e.db.execute('ALTER TABLE erp.inv RENAME COLUMN status TO "GST %"')
    e.sid = e.add(name="All", config={"kind": "postgres", "host": "db.example.com", "database": "erp", "user": "reader", "schema": "erp", "table": "inv"})
    S.pull_one(e.dg.rt.engine, e.dg.rt.store, e.dg.settings)
    e.save()
    e.db.execute("UPDATE erp.inv SET amount = 5, changed = now() WHERE invoice_id = 'I2'")
    e.now()
    assert e.now()["status"] == "unchanged" and e.read == [1] and "GST %" in e.file()["I2"]


def test_a_row_added_with_an_old_date_is_found(e):
    e.save()
    e.db.execute("UPDATE erp.inv SET changed = now() WHERE invoice_id = 'I3'")
    e.now()
    e.db.execute("INSERT INTO erp.inv VALUES ('I90', 'C9', 90, 'open', now() - interval '90 days', 90)")
    assert e.now()["rows"] == 41 and e.read == [1, None] and "I90" in e.file()


def test_a_date_in_the_future_does_not_hide_changes(e):
    e.db.execute("UPDATE erp.inv SET changed = now() + interval '5 years' WHERE invoice_id = 'I1'")
    e.save()
    e.db.execute("UPDATE erp.inv SET amount = 5, changed = now() WHERE invoice_id = 'I2'")
    e.now()
    assert e.file()["I2"]["amount"] == "5" and e.read == [2]


def test_everything_is_read_again_when_it_should_be(e):
    e.save()
    e.now()
    assert e.read != [None]
    e.now(everything=True)
    assert e.read == [None]
    with e.dg.rt.engine.begin() as conn:
        conn.execute(T.source_readings.update().values(whole_at=T.now() - timedelta(days=8)))
    e.now()
    assert e.read == [None]
    e.now()
    assert e.read != [None]
    e.db.execute("ALTER TABLE erp.inv RENAME COLUMN changed TO moved")
    assert "no column 'changed'" in e.now()["message"]


def test_a_held_pull_is_not_taken_as_read(e):
    e.save()
    e.db.execute("DELETE FROM erp.inv WHERE seq > 10")
    assert e.now()["status"] == "held" and len(e.file()) == 40
    assert e.now()["status"] == "held"
    assert e.now(accept_changes=True)["status"] == "loaded" and len(e.file()) == 10


def test_columns_that_cannot_do_it(e):
    path = f"sources/{e.sid}/reading"
    assert "not a time" in e.call("PUT", path, {"changed_by": "status", "key": "invoice_id"}, 422)["detail"]
    assert "same in several rows" in e.call("PUT", path, {"changed_by": "changed", "key": "customer_id"}, 422)["detail"]
    assert "not among" in e.call("PUT", path, {"changed_by": "changed", "key": "seq"}, 422)["detail"]
    e.save()
    e.db.execute("INSERT INTO erp.inv VALUES ('I5', 'C9', 90, 'open', now(), 90)")
    run = e.now()
    assert run["status"] == "failed" and "same in several rows" in run["message"] and "I5" not in run["message"]


def test_a_number_that_goes_up(e):
    e.db.execute("INSERT INTO erp.inv SELECT 'N' || n, 'C1', n, 'open', NULL, n FROM generate_series(5001, 5003) n")
    e.save(changed_by="seq")
    e.db.execute("INSERT INTO erp.inv VALUES ('N6000', 'C1', 1, 'open', NULL, 6000)")
    assert e.now()["rows"] == 44 and e.read == [4]


# --------------------------------------------------------------------------- what an owner did not ask for
def test_new_steps_do_not_hide_what_the_source_lost(w, monkeypatch):
    sid = w.add()
    w.pull(V1)
    monkeypatch.setattr(S, "read", lambda *a: (V1, "csv"))
    w.call("PUT", f"sources/{sid}/reading", {"steps": [{"op": "tidy"}]})
    w.pull(b"invoice_id,customer_id,amount,status\nI1,C1,10,open\n")
    assert w.last(sid)["message"] == "The number of rows fell from 5 to 1"
    w.call("PUT", f"sources/{sid}/reading", OPEN)
    w.pull(b"invoice_id,amount,status\nI1,10,open\nI2,1,open\nI3,1,open\n")
    assert w.last(sid)["status"] == "held" and "customer_id is missing" in w.last(sid)["message"]
    assert w.again(sid, V1)["status"] == "loaded"  # still the first pull of these steps
    w.call("PUT", f"sources/{sid}/reading", {"steps": []})
    w.pull(b"invoice_id,customer_id,amount\nI1,C1,10\nI2,C1,1\nI3,C2,1\n")
    assert w.last(sid)["message"] == "The column status is missing"
    assert w.again(sid, V1)["status"] == "loaded" and w.source(sid)["reading"] is None


def test_cashflow_still_asks_when_steps_leave_it_little(w, monkeypatch):
    rows = b"No,Buyer,Total,Due\n" + b"".join(b"A-%d,M,100,01/01/2026\n" % n for n in range(6))
    sid = w.add()
    w.pull(rows)
    w.call("PUT", f"sources/{sid}/cashflow", {"record_type": "invoice", "mapping": {
        "invoice_number": "No", "customer": "Buyer", "invoice_amount": "Total", "due_date": "Due"}})
    monkeypatch.setattr(S, "read", lambda *a: (rows, "csv"))
    w.call("PUT", f"sources/{sid}/reading", {"steps": [{"op": "keep", "formula": 'No = "A-1"'}]})
    w.pull(rows)
    assert w.last(sid)["status"] == "held" and "CashFlow could use 1 rows, after 6" in w.last(sid)["message"]
    assert w.again(sid, rows, accept_changes=True)["status"] == "loaded"


def test_steps_saved_while_a_pull_runs(w, monkeypatch):
    sid = w.add()
    monkeypatch.setattr(S, "read", lambda *a: (V1, "csv"))

    def reader(*a):
        w.call("PUT", f"sources/{sid}/reading", OPEN)
        return V1, "csv"
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, reader)
    assert w.last(sid)["message"].startswith("The steps were changed") and w.call("GET", "files")["items"] == []
    assert w.pull(V1) == sid and w.last(sid)["rows"] == 2


def test_an_upload_of_the_same_name_is_not_replaced_by_a_pull_of_another_kind(w, monkeypatch):
    rows = b'[{"invoice_id": "I1", "amount": 1}, {"invoice_id": "I2", "amount": 2}]'
    sid = w.add()
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings, lambda *a: (rows, "json"))
    w.dg.drain()
    w.dg.upload(w.ws, [("Invoices.csv", b"supplier_id,name\nS1,Asha\n")])
    w.dg.drain()
    monkeypatch.setattr(S, "read", lambda *a: (rows, "json"))
    w.call("PUT", f"sources/{sid}/reading", {"steps": [{"op": "tidy"}]})
    S.pull_one(w.dg.rt.engine, w.dg.rt.store, w.dg.settings)
    w.dg.drain()
    assert w.last(sid)["status"] == "loaded"
    assert sorted((f["filename"], f["status"]) for f in w.call("GET", "files")["items"]) == [
        ("Invoices.csv", "COMPLETED"), ("Invoices.csv", "COMPLETED"), ("Invoices.json", "SUPERSEDED")]


def test_an_old_row_is_found_when_a_left_out_row_goes_away(e):
    e.save(steps=[{"op": "keep", "formula": "amount > 2"}])
    e.db.execute("UPDATE erp.inv SET changed = now() WHERE invoice_id = 'I30'")
    e.now()
    e.db.execute("DELETE FROM erp.inv WHERE invoice_id = 'I1'; "
                 "INSERT INTO erp.inv VALUES ('I90', 'C9', 90, 'open', now() - interval '90 days', 90)")
    e.now()
    assert "I90" in e.file() and e.read == [1, None]


def test_a_text_that_is_no_number_is_counted():
    done = run("id,amount\n1,abc\n2,x\n3,\n4,5", {"op": "calculate", "column": "n", "formula": "number(amount) * 2"})
    assert done.notes[0]["unread"] == 2 and [r["n"] for r in done.rows] == ["", "", "", "10"]


def test_names_with_spaces_and_the_order_of_rows_are_as_in_a_pull(e):
    e.db.execute("""CREATE TABLE erp.odd (" id " text, "city" text); INSERT INTO erp.odd VALUES ('2', 'Pune'), ('1', 'pune'), ('3', 'Agra')""")
    e.sid = e.add(name="Odd", config={"kind": "postgres", "host": "db.example.com", "database": "erp", "user": "reader", "schema": "erp", "table": "odd"})
    body = {"steps": [{"op": "unique", "columns": ["city"]}, {"op": "rename", "column": "id", "to": "number"}]}
    seen = e.call("POST", f"sources/{e.sid}/reading/preview", body)
    assert seen["result"] == {"columns": ["number", "city"], "rows": [["1", "pune"], ["3", "Agra"]]}
    e.call("PUT", f"sources/{e.sid}/reading", body)
    S.pull_one(e.dg.rt.engine, e.dg.rt.store, e.dg.settings)
    S.pull_one(e.dg.rt.engine, e.dg.rt.store, e.dg.settings)
    assert e.last(e.sid)["rows"] == 2
