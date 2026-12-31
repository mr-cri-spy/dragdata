"""Saved queries: inputs that cannot change a query, nothing hidden told, and names followed when a property is renamed."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from dragdata.datagram import saved_sql as SQ
from dragdata.datagram import sql as Q
from dragdata.datagram.mcp_server import DataGramMCP, ToolError
from dragdata.datagram.visibility import EVERYTHING

from .conftest import H
from .test_sql import _ask, _rows, w  # noqa: F401

OPEN = "SELECT invoiceId FROM Invoice WHERE status = :status AND amount > :least ORDER BY 1"


def _save(w, name, query, status=200, client=None, inputs=(), **over):  # noqa: F811
    return w.call("PUT", "sql/saved", {"name": name, "query": query, "inputs": list(inputs), **over}, status, client)


def _list(w, client=None):  # noqa: F811
    return {x["name"]: x for x in w.call("GET", "sql/saved", None, 200, client)["items"]}


def _run(w, saved, status=200, client=None, **inputs):  # noqa: F811
    return w.call("POST", f"sql/saved/{saved['id']}/run", {"inputs": inputs}, status, client)


def _rename(w, tid, old, new):  # noqa: F811
    return w.call("POST", f"ontology/types/{tid}/rename-property", {"property": old, "to": new})["updated"]


def test_inputs_of_one_query(w):  # noqa: F811
    def ask(query, status=200, **inputs):
        return w.call("POST", "sql", {"query": query, "inputs": inputs}, status)
    d = w.call("POST", "sql", {"query": OPEN, "inputs": {"status": "Open", "least": 60}})
    assert d["rows"] == [["I1"], ["I3"]]
    assert "value for :least" in w.call("POST", "sql", {"query": OPEN, "inputs": {"status": "Open"}}, 422)["detail"]
    # What is filled in is a value and never a part of the query.
    assert w.call("POST", "sql", {"query": OPEN, "inputs": {"status": "' OR 1=1 --", "least": 0}})["rows"] == []
    assert ask("SELECT :a / :b, ':c', count(*) FROM Invoice -- :d", a=1, b=2)["rows"] == [[0.5, ":c", 5]]
    assert ask("SELECT invoiceId FROM Invoice ORDER BY 1 LIMIT :n", n=2)["rows"] == [["I1"], ["I2"]]
    assert "Give each input a name" in ask("SELECT ?", 422)["detail"] and "not 1" in ask("SELECT :1", 422)["detail"]
    assert "Give it as text" in ask("SELECT :a", 422, a=10 ** 400)["detail"]


def test_save_run_replace_and_delete(w):  # noqa: F811
    v = w.member("v@example.com", "viewer")
    inputs = [{"name": "least", "type": "number", "default": "0"}, {"name": "gone", "type": "date"}]
    done = _save(w, " Open  ones ", OPEN, inputs=inputs, description="Not paid")
    got = _list(w, v)["Open ones"]
    assert (got["problem"], got["by"], got["description"]) == (None, "admin@example.com", "Not paid")
    assert got["inputs"] == [{"name": "status", "type": "text", "default": None}, {"name": "least", "type": "number", "default": 0}]
    run = f"sql/saved/{done['id']}/run"
    assert w.call("POST", run, {"inputs": {"status": "Open"}}, 200, v)["rows"] == [["I1"], ["I3"]]
    assert w.call("POST", run, {"inputs": {"status": "Open", "least": "70.5"}}, 200, v)["rows"] == [["I1"]]
    for bad, why in (({}, ":status"), ({"status": "Open", "least": "many"}, "a number"), ({"status": "Open", "x": 1}, "no input x"), ({"status": True}, "a text")):
        assert why in w.call("POST", run, {"inputs": bad}, 422)["detail"]
    assert "already" in _save(w, "open ones", "SELECT 1", 409)["detail"]
    assert _save(w, "Open Ones", "SELECT 1", replaces=got["version"]) == done and _run(w, done)["rows"] == [[1]]
    assert "Someone changed" in _save(w, "Open Ones", "SELECT 2", 409, replaces=got["version"])["detail"]
    _save(w, "Mine", "SELECT 1", 403, v)
    w.call("DELETE", f"sql/saved/{done['id']}", None, 403, v)
    w.call("DELETE", f"sql/saved/{done['id']}")
    w.call("DELETE", f"sql/saved/{done['id']}", None, 404)
    _run(w, done, 404)
    assert _list(w) == {} and [a["action"] for a in w.get("audit")["items"][:3]] == ["query.deleted", "query.saved", "query.saved"]


def test_days_and_yes_or_no(w):  # noqa: F811
    q = _save(w, "Due", "SELECT invoiceId FROM Invoice WHERE dueDate < :before AND :all ORDER BY 1",
              inputs=[{"name": "before", "type": "date"}, {"name": "all", "type": "yesno", "default": True}])
    assert _run(w, q, before="2026-02-12")["rows"] == [["I1"], ["I2"]] and _run(w, q, before="2026-02-12", all=False)["rows"] == []
    assert "a day" in _run(w, q, 422, before="12 Feb")["detail"] and "yes or no" in _run(w, q, 422, before="2026-02-12", all=1)["detail"]


def test_replacing_is_for_the_one_that_was_seen(w):  # noqa: F811
    first = _save(w, "Same", "SELECT 1")
    seen = _list(w)["Same"]["version"]
    w.call("DELETE", f"sql/saved/{first['id']}")
    again = _save(w, "Same", "SELECT 1")
    assert "Someone changed" in _save(w, "Same", "SELECT 2", 409, replaces=seen)["detail"] and _run(w, again)["rows"] == [[1]]


def test_small_things_about_inputs(w):  # noqa: F811
    q = _save(w, "Prefixes", "SELECT :a, @a, $a, 1 AS total$usd", inputs=[{"name": "a", "default": ""}])
    assert _list(w)["Prefixes"]["inputs"] == [{"name": "a", "type": "text", "default": None}]
    assert "value for :a" in _run(w, q, 422, a="")["detail"] and _run(w, q, a="x")["rows"] == [["x", "x", "x", 1]]
    assert "digits" in w.call("POST", "sql", {"query": "SELECT 1", "inputs": {"": 10 ** 400}}, 422)["detail"]


def test_a_rename_to_and_from_a_name_that_sqlite_has(w):  # noqa: F811
    q = _save(w, "All", "SELECT sum(amount) FROM Invoice")
    before = _run(w, q)["rows"]
    assert _rename(w, w.inv, "amount", "rowid").count("1 saved query") == 1
    assert _list(w)["All"]["query"] == "SELECT sum(rowid_2) FROM Invoice" and _run(w, q)["rows"] == before
    _rename(w, w.inv, "rowid", "worth")
    assert _list(w)["All"]["query"] == "SELECT sum(worth) FROM Invoice" and _run(w, q)["rows"] == before


def test_a_column_is_called_the_same_for_every_reader(w):  # noqa: F811
    for name, prop in (("rowid", "paid"), ("rowid_2", "amount")):
        w.call("PUT", f"ontology/types/{w.inv}/formulas", {"name": name, "formula": prop})
    q = _save(w, "First", "SELECT sum(rowid_2) FROM Invoice")
    v = w.member("v@example.com", "viewer")
    assert _run(w, q, client=v)["rows"]
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "owner"})
    _run(w, q, 404, v)


def test_what_is_not_saved(w, monkeypatch):  # noqa: F811
    for query in ("SELECT nothing FROM Invoice", "DELETE FROM Invoice", "SELECT ?", "SELECT " + ", ".join(f":a{i}" for i in range(11)), "SELECT :" + "a" * 41):
        _save(w, "Bad", query, 422)
    _save(w, "  ", "SELECT 1", 422)
    _save(w, "Bad", "SELECT :a", 422, inputs=[{"name": "a", "type": "number", "default": "x"}])
    monkeypatch.setattr(SQ, "MAX_PER_WORKSPACE", 1)
    _save(w, "One", "SELECT 1")
    _save(w, "Two", "SELECT 1", 409)


def test_nothing_hidden_is_told(w):  # noqa: F811
    v, e = w.member("v@example.com", "viewer"), w.member("e@example.com", "editor")
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "owner"})
    ids = [_save(w, n, f"SELECT count(*) FROM Invoice WHERE {n} > 10") for n in ("paid", "balance", "amount")]
    everything = _save(w, "All of it", "SELECT * FROM Invoice")
    assert [*_list(w)] == ["All of it", "amount", "balance", "paid"]
    for c in (v, e):
        assert [*_list(w, c)] == ["All of it", "amount"] and "paid" not in _run(w, everything, client=c)["columns"]
        assert _run(w, ids[0], 404, c) == _run(w, {"id": "sq_no"}, 404, c)
    _save(w, "paid", "SELECT 1", 409, e, replaces=_list(w)["paid"]["version"])
    w.call("DELETE", f"sql/saved/{ids[0]['id']}", None, 404, e)
    used = w.call("GET", f"ontology/types/{w.inv}/usage", None, 200, e)["used_by"]
    assert {u["title"] for u in used if u["kind"] == "query"} == {"All of it", "amount"}


def test_a_broken_one_is_shown_to_who_can_repair_it(w):  # noqa: F811
    v = w.member("v@example.com", "viewer")
    q = _save(w, "Balance", "SELECT balance FROM Invoice")
    w.call("DELETE", f"ontology/types/{w.cust}/formulas/owed")
    w.call("DELETE", f"ontology/types/{w.inv}/formulas/balance")
    assert "no column balance" in _list(w)["Balance"]["problem"] and _list(w, v) == {}
    _run(w, q, 404)


def test_a_rename_is_followed(w):  # noqa: F811
    q = {
        "plain": 'SELECT status, sum(amount) AS total, \'amount\' AS "x" FROM Invoice GROUP BY status -- amount\nORDER BY 1',
        "quoted": 'SELECT "amount", [amount], `amount`, :amount FROM Invoice i WHERE i . amount > 100.10 ORDER BY 1',
        "star": "SELECT * FROM Invoice ORDER BY invoiceId",
        "other": "SELECT name AS amount FROM Customer ORDER BY 1",
        "nested": "WITH big AS (SELECT amount, invoiceId FROM Invoice WHERE amount > 60) SELECT max(amount) FROM big",
    }
    ids = {n: _save(w, n, text) for n, text in q.items()}

    def rows():
        return {n: w.call("POST", f"sql/saved/{i['id']}/run", {"inputs": {"amount": 1} if n == "quoted" else {}})["rows"] for n, i in ids.items()}
    before = rows()
    assert "3 saved queries" in _rename(w, w.inv, "amount", "group")
    assert rows() == before
    now = {n: s["query"] for n, s in _list(w).items()}
    assert (now["star"], now["other"]) == (q["star"], q["other"])
    assert now["plain"] == 'SELECT status, sum("group") AS total, \'amount\' AS "x" FROM Invoice GROUP BY status -- amount\nORDER BY 1'


def test_a_corrected_column_says_what_is_left(w):  # noqa: F811
    _save(w, "taken", "SELECT amount AS total FROM Invoice ORDER BY total")
    m = next(m for m in w.get("ontology")["mappings"] if m["property_name"] == "amount")
    done = w.call("PATCH", f"ontology/mappings/{m['id']}", {"property_name": "total"})
    assert any(u.endswith("by a person") for u in done["updated"])


def test_a_rename_of_a_name_that_two_tables_have(w):  # noqa: F811
    w.dg.upload(w.ws, [("vendors.csv", b"vendor_id,name\nV1,Asha\nV2,Zed\n")])
    good = _save(w, "good", "SELECT c.name, v.name FROM Customer c JOIN Vendor v ON v.name = c.name")
    _save(w, "unsure", "SELECT c.name FROM Customer c WHERE name IN (SELECT name FROM Vendor)")
    _save(w, "taken", "SELECT c.city, c.phone AS town FROM Customer c ORDER BY town")
    _rename(w, w.cust, "city", "town")
    assert "c.city" in _list(w)["taken"]["query"] and _list(w)["taken"]["problem"]
    vendor = next(t["id"] for t in w.get("ontology")["object_types"] if t["name"] == "Vendor")
    done = _rename(w, vendor, "name", "called")
    assert "1 saved query" in done and "1 saved query needs the new name written in by a person" in done
    assert _list(w)["good"]["query"] == "SELECT c.name, v.called FROM Customer c JOIN Vendor v ON v.called = c.name"
    assert _run(w, good)["rows"] == [["Asha", "Asha"]]


def test_what_uses_it(w):  # noqa: F811
    _save(w, "Owed by city", "SELECT c.city, sum(i.balance) FROM Invoice i JOIN Invoice_to_Customer l ON l.from_id = i._id JOIN Customer c ON c._id = l.to_id GROUP BY 1")
    use = next(u for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"] if u["kind"] == "query")
    how = {r["property"]: r["how"] for r in use["reads"]}
    assert use["title"] == "Owed by city" and how["balance"] == "reads it" and how["amount"] == "through the formula balance" and "joins over" in how[None]


def test_agents_run_a_saved_one(w):  # noqa: F811
    server = DataGramMCP(w.dg.rt.engine, w.ws, w.dg.settings)
    _save(w, "Open ones", OPEN, inputs=[{"name": "least", "type": "number", "default": 0}])
    _save(w, "Broken later", "SELECT owed FROM Customer")
    w.call("DELETE", f"ontology/types/{w.cust}/formulas/owed")
    [told] = server.sql({})["saved"]
    assert told["name"] == "Open ones" and [i["name"] for i in told["inputs"]] == ["status", "least"] and "by" not in told and "query" not in told
    assert server.sql({"saved": "Open ones", "inputs": {"status": "Paid"}})["query"] == OPEN
    assert server.sql({"saved": "open ones", "inputs": {"status": "Paid"}})["rows"] == [["I2"], ["I4"]]
    assert server.sql({"query": OPEN, "inputs": {"status": "Paid", "least": 10}})["rows"] == [["I2"]]
    for bad in ({"saved": "Open ones"}, {"saved": "None"}, {"saved": "Open ones", "query": "SELECT 1"}, {"query": "SELECT :a", "inputs": {"a": [1]}}):
        with pytest.raises(ToolError):
            server.sql(bad)


def test_two_people_save_the_same_name(w):  # noqa: F811
    def one(i):
        return w.dg.client.put(f"/api/dg/workspaces/{w.ws}/sql/saved", json={"name": "Same", "query": f"SELECT {i}"}, headers=H).status_code
    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(one, range(4))) == [200, 409, 409, 409]
    assert Q.MAX_ROWS and _rows(w, "SELECT 1") == [[1]] and _ask(w, "SELECT 2")["rows"] == [[2]]


def test_a_running_total_can_be_saved(w):  # noqa: F811
    made = w.call("PUT", "sql/saved", {"name": "Running", "query": "SELECT sum(amount) OVER (ORDER BY invoiceId) / :by FROM Invoice", "inputs": [{"name": "by", "type": "number", "default": 1}]})
    first = w.call("POST", f"sql/saved/{made['id']}/run", {"inputs": {"by": 2}})
    whole = w.call("POST", f"sql/saved/{made['id']}/run", {"inputs": {}})
    assert first["columns"] == ["sum(amount) OVER (ORDER BY invoiceId) / :by"] and first["rows"][0][0] * 2 == whole["rows"][0][0]


def test_an_answer_names_the_types_it_only_counts(w):  # noqa: F811
    """So that a count of closed records does not go to a model."""
    w.call("PUT", f"ontology/types/{w.cust}/formulas", {"name": "bills", "formula": "count(Invoice)"})

    def types(query):
        with w.dg.rt.engine.connect() as conn, Q.Question(conn, w.ws, query, EVERYTHING, {}, 5) as q:
            q.answer(rows=1)
            return SQ.types(q, q.used)
    assert types("SELECT bills FROM Customer") == {w.cust, w.inv}
    assert types("SELECT name FROM Customer") == {w.cust}
