"""SQL over the objects: joins and exact sums, one sandbox for each question, and nothing hidden to be found."""
from __future__ import annotations

import json
import time

import pytest
import sqlalchemy as sa

from dragdata.datagram import sql as Q
from dragdata.datagram.mcp_server import DataGramMCP

from .conftest import H
from .test_actions import Client


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [
        ("customers.csv", b"customer_id,name,city,phone\nC1,Asha,Pune,5550184321\nC2,Bose,Goa,5550184322\nC3,Chand,Pune,\n"),
        ("invoices.csv", b"invoice_id,customer_id,amount,paid,status,due_date\nI1,C1,100.10,40,Open,2026-01-05\nI2,C1,200.20,200.20,Paid,2026-02-11\n"
                         b"I3,C2,70,,Open,2026-04-01\nI4,C2,5,0,Paid,\nI5,C9,-20,0,Open,2026-04-30\n")])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    c.inv, c.cust = c.types["Invoice"]["id"], c.types["Customer"]["id"]
    c.call("PUT", f"ontology/types/{c.inv}/formulas", {"name": "balance", "formula": "amount - first(paid, 0)"})
    c.call("PUT", f"ontology/types/{c.cust}/formulas", {"name": "owed", "formula": "total(Invoice, balance)"})
    c.tables = {t["name"]: t for t in c.get("sql/tables")["items"]}
    return c


def _ask(w, query, client=None, status=200):
    return w.call("POST", "sql", {"query": query}, status, client)


def _rows(w, query, client=None):
    return _ask(w, query, client)["rows"]


def _no(w, query):
    return _ask(w, query, status=422)["detail"]


def test_the_tables(w):
    assert {n: t["kind"] for n, t in w.tables.items()} == {"Customer": "type", "Invoice": "type", "Invoice_to_Customer": "link"}
    link = w.tables["Invoice_to_Customer"]
    assert (link["from"], link["to"]) == ("Invoice", "Customer") and [c["name"] for c in link["columns"]] == ["from_id", "to_id"]
    columns = {c["name"]: c for c in w.tables["Invoice"]["columns"]}
    assert {"_id", "_title", "invoiceId", "amount", "balance"} <= columns.keys() and columns["balance"]["formula"]


def test_grouping_and_adding_up(w):
    d = _ask(w, "SELECT status, count(*) AS n, sum(amount) AS total, avg(amount) FROM Invoice GROUP BY status ORDER BY status")
    assert d["columns"] == ["status", "n", "total", "avg(amount)"] and not d["more"]
    assert d["rows"] == [["Open", 3, 150.1, 50.0333333333333], ["Paid", 2, 205.2, 102.6]]
    assert _rows(w, "SELECT invoiceId, balance FROM Invoice ORDER BY balance DESC, invoiceId") == [["I3", 70], ["I1", 60.1], ["I4", 5], ["I2", 0], ["I5", -20]]
    assert _rows(w, "SELECT name, owed FROM Customer ORDER BY 1") == [["Asha", 60.1], ["Bose", 75], ["Chand", 0]]
    assert _rows(w, "SELECT invoiceId, sum(amount) OVER (ORDER BY invoiceId ROWS 1 PRECEDING) FROM Invoice") == [
        ["I1", 100.1], ["I2", 300.3], ["I3", 270.2], ["I4", 75], ["I5", -15]]


def test_a_share_is_not_cut_to_a_whole_number(w):
    assert _rows(w, "SELECT count(paid) / count(*), sum(status = 'Open') / count(*), count(DISTINCT status), sum(amount) FILTER (WHERE status = 'x') FROM Invoice") == [[0.8, 0.6, 2, None]]
    assert _rows(w, "SELECT sum(x), avg(x) FROM (SELECT 0.1 AS x UNION ALL SELECT 0.2)") == [[0.3, 0.15]] and _rows(w, "SELECT 0.1 + 0.2") == [[0.3]]


def test_a_window_that_no_row_is_in_yet(w):
    # Python's sqlite3 ends the whole process here if sum, avg or count is a window function written in Python.
    for f, empty in (("count(*)", 0), ("sum(amount)", None), ("avg(amount)", None), ("count(amount)", 0)):
        assert _rows(w, f"SELECT {f} FILTER (WHERE amount > 150) OVER (ORDER BY invoiceId) FROM Invoice")[0] == [empty]
        assert _rows(w, f"SELECT {f} OVER (ORDER BY invoiceId ROWS BETWEEN 3 PRECEDING AND 2 PRECEDING) FROM Invoice")[0] == [empty]
        assert _rows(w, f"SELECT {f} OVER x FROM Invoice WINDOW x AS (ORDER BY invoiceId ROWS BETWEEN 2 FOLLOWING AND 3 FOLLOWING)")[-1] == [empty]
    d = _ask(w, "SELECT avg(sum(DISTINCT /* ) */ (amount))) OVER () / 2, ')' FROM Invoice")
    assert d["columns"] == ["avg(sum(DISTINCT /* ) */ (amount))) OVER () / 2", "')'"] and d["rows"] == [[177.65, ")"]]
    assert "sum and avg need numbers" in _no(w, "SELECT sum(status) OVER (ORDER BY invoiceId) FROM Invoice")


def test_no_rows_and_division(w):
    assert _rows(w, "SELECT count(*), count(amount), count(DISTINCT amount), sum(amount), avg(amount) FROM Invoice WHERE 0") == [[0, 0, 0, None, None]]
    assert _rows(w, "SELECT 1/2, 12/3/2, 7%4/2, 2*3/4, 1/0, '1/2', 1 /* / */ /4 -- / 3") == [[0.5, 2, 1.5, 1.5, None, "1/2", 0.25]]


def test_what_a_formula_adds_up_is_counted(w, monkeypatch):
    # Three customers and the one that is only referred to. ``owed`` also reads the five invoices and their links.
    monkeypatch.setattr(Q, "MAX_READ", 4)
    assert len(_rows(w, "SELECT name FROM Customer")) == 3
    assert "at most 4" in _no(w, "SELECT owed FROM Customer")
    # SQL has a rowid of its own, so this formula gets another name there. It is counted all the same.
    w.call("PUT", f"ontology/types/{w.cust}/formulas", {"name": "rowid", "formula": "total(Invoice, balance)"})
    assert "at most 4" in _no(w, "SELECT rowid_2 FROM Customer")
    monkeypatch.setattr(Q, "MAX_READ", 200)
    assert _rows(w, "SELECT rowid_2 FROM Customer ORDER BY name")[0] == [60.1]
    monkeypatch.setattr(Q, "READ_SECONDS", -1.0)
    assert "Reading the objects took longer" in _no(w, "SELECT name FROM Customer")


def test_the_database_stops_too(w, monkeypatch):
    engine = w.dg.rt.engine
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite has no such limit")
    q = Q.Question.__new__(Q.Question)
    q.seconds = None
    with engine.connect() as conn:
        q.until = time.monotonic() + 0.2
        with pytest.raises(Q.ActionError, match="took longer"), q._no_longer(conn):
            conn.execute(sa.text("SELECT pg_sleep(5)"))
        q.until = time.monotonic() + 5
        with q._no_longer(conn):
            assert conn.execute(sa.text("SHOW statement_timeout")).scalar() != "0"
        assert conn.execute(sa.text("SHOW statement_timeout")).scalar() == "0"


def test_joins_over_links(w):
    q = ("SELECT c.name, sum(i.amount) FROM Customer c JOIN Invoice_to_Customer l ON c._id = l.to_id "
         "JOIN Invoice i ON i._id = l.from_id GROUP BY c._id ORDER BY 1")
    assert _rows(w, q) == [["Asha", 300.3], ["Bose", 75]]
    # C9 is only referred to: nothing is known about it, so it is no row, and the answer says so.
    d = _ask(w, "SELECT count(*) FROM Customer")
    assert d["rows"] == [[3]] and "1 that other records only refer to" in d["notes"][0]
    assert _ask(w, "SELECT count(*) FROM Invoice")["notes"] == []


def test_capitals_in_a_table_name_make_no_difference_to_a_count(w):
    """SQLite gives the name as the query has it when no column is read. The table was then left empty, and the count was 0."""
    for name in ("invoice", "INVOICE", '"invoice"', "main.invoice"):
        assert _rows(w, f"SELECT count(*) FROM {name}") == [[5]], name
    assert _rows(w, "SELECT count(*) FROM invoice AS i") == [[5]]
    assert _rows(w, "SELECT (SELECT count(*) FROM invoice), count(paid) FROM Invoice") == [[5, 4]]
    assert _rows(w, "SELECT EXISTS (SELECT 1 FROM invoice), (SELECT 1 FROM invoice LIMIT 1)") == [[1, 1]]
    links = _rows(w, "SELECT count(*) FROM Invoice_to_Customer")
    assert links[0][0] > 0 and _rows(w, "SELECT count(*) FROM invoice_TO_customer") == links
    assert _rows(w, "WITH invoice AS (SELECT 1 AS a) SELECT count(*) FROM invoice") == [[1]]  # a name the query made itself


def test_only_what_is_read_is_loaded(w, monkeypatch):
    filled = []
    fill = Q.Question._fill
    monkeypatch.setattr(Q.Question, "_fill", lambda self, conn, ws, t, read: (filled.append((t.name, read - {""})), fill(self, conn, ws, t, read))[1])
    _ask(w, "WITH big AS (SELECT * FROM (SELECT invoiceId, amount FROM Invoice)) SELECT count(*) FROM big WHERE amount > 50")
    assert [(n, r - {"invoiceId"}) for n, r in filled] == [("Invoice", {"amount"})]
    monkeypatch.setattr(Q, "MAX_READ", 4)
    assert "This reads 5 objects" in _no(w, "SELECT amount FROM Invoice") and _rows(w, "SELECT 1") == [[1]]


@pytest.mark.parametrize("query", [
    "DELETE FROM Invoice", "UPDATE Invoice SET amount = 1", "INSERT INTO Invoice (amount) VALUES (1)", "DROP TABLE Invoice",
    "CREATE TABLE x (a)", "ATTACH 'x.db' AS x", "PRAGMA table_info(Invoice)", "VACUUM INTO 'x.db'", "BEGIN", "SELECT load_extension('x')",
    "SELECT sql FROM sqlite_master", "SELECT * FROM pragma_database_list", "SELECT value FROM json_each('[1]')", "SELECT rowid FROM Invoice"])
def test_nothing_but_reading(w, query, tmp_path, monkeypatch):
    (tmp_path / "here").mkdir()
    monkeypatch.chdir(tmp_path / "here")
    _no(w, query)
    assert not list((tmp_path / "here").iterdir()) and _rows(w, "SELECT count(*) FROM Invoice") == [[5]]


def test_a_query_cannot_run_on(w, monkeypatch):
    monkeypatch.setattr(Q, "SECONDS", 0.3)
    for q in ("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT count(*) FROM r",
              "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r WHERE n < 0"):
        began = time.monotonic()
        assert "took longer" in _no(w, q) and time.monotonic() - began < 3
    monkeypatch.setattr(Q, "SECONDS", 5.0)  # these end by themselves, also on a slow machine
    assert "characters" in _no(w, "SELECT hex(zeroblob(150000))")
    d = _ask(w, "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r LIMIT 5000")
    assert len(d["rows"]) == Q.MAX_ROWS and d["more"]


def test_what_went_wrong_is_said(w):
    assert "no column Phoen" in _no(w, 'SELECT "Phoen" FROM Customer')  # SQLite alone would answer with the text Phoen
    assert _rows(w, "SELECT \"name\" FROM Customer WHERE city = 'Goa' -- \"x\"") == [["Bose"]]
    assert _rows(w, "SELECT '\"a\"', 'it''s', name AS \"The \"\"name\"\"\" FROM Customer ORDER BY name LIMIT 1") == [['"a"', "it's", "Asha"]]
    assert "There are: Customer, Invoice" in _no(w, "SELECT * FROM Nope")
    assert "one query at a time" in _no(w, "SELECT 1; SELECT 2") and _rows(w, "SELECT 1;") == [[1]]
    assert "need numbers" in _no(w, "SELECT sum(name) FROM Customer")
    assert "syntax error" in _no(w, "SELEC 1")
    _ask(w, "", status=422)
    _ask(w, "SELECT '\x00'", status=422)


def test_names_that_sql_uses_itself(dg):
    c = Client(dg)
    dg.upload(c.ws, [("orders.csv", b"order_id,group,Group Name\nO1,a,x\nO2,b,y\n")])
    t = next(t for t in c.get("sql/tables")["items"] if t["name"] == "Order")
    assert t["write"] == '"Order"' and _rows(c, 'SELECT count(*) FROM "Order"') == [[2]]
    assert 'double quotes: "Order"' in _no(c, "SELECT * FROM Order")
    d = _ask(c, "SELECT " + ", ".join(x["write"] for x in t["columns"]) + ' FROM "Order"')
    assert len(d["rows"]) == 2 and d["columns"] == [x["name"] for x in t["columns"]]


def test_long_and_wrong_numbers(dg):
    c = Client(dg)
    dg.upload(c.ws, [("accounts.csv", b"account_id,number,amount\nA1,12345678901234567,10\nA2,12345678901234568,20\n")])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    d = _ask(c, "SELECT number, amount FROM Account ORDER BY number")
    assert d["rows"] == [["12345678901234567", 10], ["12345678901234568", 20]]
    from dragdata.datagram import db as T
    o = T.objects
    with dg.rt.engine.begin() as conn:
        conn.execute(T.object_types.update().where(T.object_types.c.name == "Account").values(properties=[
            {"name": "accountId", "type": "text"}, {"name": "number", "type": "integer"}, {"name": "amount", "type": "decimal"}]))
        conn.execute(o.update().where(o.c.key_value == "a1").values(properties={"accountId": "A1", "number": 12345678901234567, "amount": "n/a"}))
    d = _ask(c, "SELECT number, amount FROM Account ORDER BY number")
    assert d["rows"] == [["12345678901234567", None], ["12345678901234568", 20]]
    assert "Account.number is kept as text" in " ".join(d["notes"]) and "Account.amount is empty for 1 because" in " ".join(d["notes"])


def test_hidden_values_are_not_there(w):
    viewer = w.member("v@example.com", "viewer")
    w.call("PUT", f"ontology/types/{w.cust}/visibility", {"property": "phone", "visible_to": "editor"})
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "owner"})
    seen = {t["name"]: {c["name"] for c in t["columns"]} for t in w.call("GET", "sql/tables", client=viewer)["items"]}
    assert "phone" not in seen["Customer"] and not {"paid", "balance"} & seen["Invoice"] and "owed" not in seen["Customer"]  # nor what is worked out from it
    for q in ("SELECT phone FROM Customer", "SELECT balance FROM Invoice", "SELECT owed FROM Customer"):
        assert "no column" in _ask(w, q, viewer, 422)["detail"]
        assert _rows(w, q)
    assert "5550184321" not in json.dumps(_ask(w, "SELECT * FROM Customer", viewer))
    # An agent gets what everyone may see, whoever set it up.
    server = DataGramMCP(w.dg.rt.engine, w.ws, w.dg.settings)
    assert "phone" not in json.dumps(server.sql({}))
    out = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "datagram_sql", "arguments": {"query": "SELECT phone FROM Customer"}}})
    assert out["result"]["isError"]


def test_agents(w):
    server = DataGramMCP(w.dg.rt.engine, w.ws, w.dg.settings)
    tables = {t["write"]: t for t in server.sql({})["tables"]}
    assert tables["Invoice"]["columns"]["amount"] == "decimal"
    assert server.sql({"query": "SELECT name FROM Customer ORDER BY 1", "limit": 2}) == {
        "columns": ["name"], "rows": [["Asha"], ["Bose"]], "more": True, "notes": ["Customer leaves out 1 that other records only refer to, so nothing is known about them"]}


def test_export_and_a_limited_member(w):
    v = w.member("v@example.com", "viewer")
    r = v.post(f"/api/dg/workspaces/{w.ws}/sql/export.csv", json={"query": "SELECT name, '=1+1' AS x FROM Customer ORDER BY 1"}, headers=H)
    assert r.status_code == 200 and r.text.splitlines() == ["name,x", "Asha,'=1+1", "Bose,'=1+1", "Chand,'=1+1"]
    entry = next(e for e in w.get("audit")["items"] if e["action"] == "objects.exported")
    assert (entry["target"], entry["detail"]) == ("sql", {"rows": 3})  # not the query, which can hold a value
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "v@example.com")
    w.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": w.cust, "property": "city", "values": ["Goa"]}]})
    _ask(w, "SELECT 1", v, 403)
    w.call("GET", "sql/tables", None, 403, v)
    _ask(w, "SELECT 1", w.dg.new_user("s@example.com"), 404)


def test_a_draft_shows_its_own_formula(w):
    d = w.call("POST", "drafts", {"name": "Twice"})["id"]

    def ask(**extra):
        return w.dg.client.post(f"/api/dg/workspaces/{w.ws}/sql", json={"query": "SELECT twice FROM Invoice WHERE invoiceId = 'I3'"}, headers={**H, **extra})
    r = w.dg.client.put(f"/api/dg/workspaces/{w.ws}/ontology/types/{w.inv}/formulas", json={"name": "twice", "formula": "amount * 2"}, headers={**H, "X-DataGram-Draft": d})
    assert r.status_code == 200, r.text
    assert ask().status_code == 422 and ask(**{"X-DataGram-Draft": d}).json()["rows"] == [[140]]
