"""The map of what feeds what: it must agree with the definitions, and tell a reader nothing they may not see."""
from __future__ import annotations

import pytest

from dragdata.datagram import db as T
from dragdata.datagram import flow as F

from .test_combine import BY_REGION, INVOICES, WITH_CUSTOMER, Work, viewer


@pytest.fixture
def w(dg):
    dg.rt.worker.stop()
    w = Work(dg)
    w.make(WITH_CUSTOMER, BY_REGION)
    w.types = {t["name"]: t["id"] for t in w.call("GET", "ontology")["object_types"]}
    invoice, customer = w.types["Invoice"], w.types["Customer"]
    w.call("PUT", "measures", {"kind": "metric", "name": "billed", "title": "Billed", "object_type_id": invoice, "aggregate": "sum", "property": "amount"})
    w.call("PUT", "measures", {"kind": "metric", "name": "count", "title": "Invoices", "object_type_id": invoice})
    w.call("PUT", "measures", {"kind": "metric", "name": "average", "title": "Average", "object_type_id": invoice, "aggregate": "sum", "property": "amount", "over": "count"})
    w.call("PUT", "measures", {"kind": "rule", "name": "north", "title": "In the north", "object_type_id": customer,
                               "conditions": [{"property": "region", "op": "eq", "value": "North"}]})
    w.call("PUT", "action-types", {"name": "chase", "title": "Chase", "object_type_id": customer,
                                   "edits": [{"op": "set_property", "property": "chased_on", "special": "today"}]})
    w.call("POST", "automations", {"rule": "north", "action": "chase", "parameters": {}})
    w.call("POST", "dashboards", {"name": "Money", "tiles": [
        {"kind": "number", "measure": "average"}, {"kind": "list", "object_type_id": customer, "columns": ["region"]}]})
    return w


def _flow(w, client=None):
    d = w.call("GET", "flow", client=client)
    names = {n["id"]: n["title"] for n in d["nodes"]}
    return d, {(names[e["from"]], names[e["to"]]): e["how"] for e in d["edges"]}


def test_the_map_runs_from_files_to_dashboards(w):
    d, edges = _flow(w)
    assert edges[("invoices.csv", "Sales by region")] == edges[("customers.csv", "Sales by region")] == "is combined into it"
    assert ("receipts.csv", "Sales by region") not in edges
    assert {("invoices.csv", "Invoice"), ("customers.csv", "Customer"), ("Invoice", "Billed"), ("Customer", "In the north"), ("Customer", "Chase"),
            ("Invoices", "Average"), ("Average", "Money"), ("Customer", "Money"), ("In the north", "Chase")} <= set(edges)
    assert ("Invoice", "Money") not in edges  # it goes there through a metric, which the map already shows
    made = next(n for n in d["nodes"] if n["title"] == "Sales by region")
    assert made["kind"] == "combined" and made["rows"] == 3 and not made["problem"] and made["at"]
    assert not any(n["title"] == "Sales by region.csv" for n in d["nodes"])
    ids = [n["id"] for n in d["nodes"]]
    assert len(ids) == len(set(ids)) and {x for e in d["edges"] for x in (e["from"], e["to"])} <= set(ids)


def test_a_combined_table_that_never_ran_says_so(w):
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.source_runs.delete())
    assert "Not worked out yet" in {n.get("problem") for n in _flow(w)[0]["nodes"]}


def test_a_deleted_file_leaves_the_map_and_a_newer_version_takes_the_place_of_the_old(w):
    w.dg.upload(w.ws, [("invoices.csv", INVOICES + b"I5,C1,5,2026-04-01\n")])
    d, _ = _flow(w)
    assert [n["rows"] for n in d["nodes"] if n["title"] == "invoices.csv"] == [5]
    receipts = next(n["id"] for n in d["nodes"] if n["title"] == "receipts.csv")
    w.call("DELETE", f"files/{receipts}")
    assert "receipts.csv" not in {n["title"] for n in _flow(w)[0]["nodes"]}


def test_many_alike_files_are_one_step_unless_something_names_them(w, monkeypatch):
    w.dg.upload(w.ws, [(f"receipts {k}.csv", f"receipt_id,invoice,paid\nX{k},I1,{k}\n".encode()) for k in "123"])
    assert sum("receipts" in n["title"] for n in _flow(w)[0]["nodes"]) == 4
    monkeypatch.setattr(F, "MANY", 2)
    d, edges = _flow(w)
    many = [n for n in d["nodes"] if "files such as" in n["title"]]
    assert len(many) == 1 and many[0]["title"].startswith("4 files such as receipts") and many[0]["rows"] == 6
    assert ("invoices.csv", "Sales by region") in edges


def test_a_viewer_sees_no_pulls_or_automations_and_a_limited_one_no_map(w):
    c = viewer(w)
    w.call("POST", "sources", {"name": "Bank feed", "config": {"kind": "web", "url": "https://example.com/a.csv"}, "every": "day"})
    assert "Bank feed" in {n["title"] for n in _flow(w)[0]["nodes"]}
    d, edges = _flow(w, c)
    assert "Bank feed" not in {n["title"] for n in d["nodes"]} and ("In the north", "Chase") not in edges
    assert ("invoices.csv", "Sales by region") in edges
    assert ("invoices.csv", "Customer") in edges  # it names customers, and one that no other file knows comes from it
    w.call("PUT", f"ontology/types/{w.types['Customer']}/visibility", {"property": "region", "visible_to": "owner"})
    w.call("GET", "flow", client=c, expect=403)


def test_a_combined_table_that_cannot_be_made_says_so(w):
    before = _flow(w)[1]
    assert before[("In the north", "Chase")] == "asks for it by itself"
    def made():
        return next(n for n in _flow(w)[0]["nodes"] if n["title"] == "Sales by region")
    w.dg.upload(w.ws, [("invoices.csv", INVOICES + b"I5,C1,5,2026-04-01\n")])
    assert made()["problem"].startswith("Out of date")
    w.run()
    assert made()["problem"] is None and made()["rows"] == 3
    w.dg.upload(w.ws, [("invoices.csv", INVOICES.replace(b"customer_id", b"buyer"))])
    w.run()
    assert made()["problem"].startswith(("Failed", "Held")) and made()["rows"] == 3
