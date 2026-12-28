"""What depends on a file, a type or a property. The preview of a delete must match the delete."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import impact
from dragdata.datagram import measures as M

from .conftest import H
from .test_actions import Client, _mcp

CUSTOMERS = b"customer_id,name,city\nC1,Asha Traders,Pune\nC2,Bose Metals,Goa\n"
ORDERS = b"order_id,customer_id,amount,status\nO1,C1,100,open\nO2,C1,50,open\nO3,C2,70,paid\n"
MORE = b"order_id,customer_id,amount,status\nO3,C2,90,paid\nO4,C2,10,open\n"


@pytest.fixture
def w(dg):
    c = Client.__new__(Client)
    c.dg, c.c, c.ws = dg, dg.client, dg.workspace()
    for f in (("customers.csv", CUSTOMERS), ("orders.csv", ORDERS), ("more.csv", MORE)):
        dg.upload(c.ws, [f])
    c.types = {t["name"]: t for t in c.get("ontology")["object_types"]}
    c.files = {f["filename"]: f["id"] for f in c.get("files")["items"]}
    order, customer = c.types["Order"]["id"], c.types["Customer"]["id"]
    link = next(x["id"] for x in c.get("ontology")["link_types"] if {x["source_type_id"], x["target_type_id"]} == {order, customer})
    for body in (
            {"kind": "metric", "name": "total", "title": "Total ordered", "object_type_id": order, "aggregate": "sum", "property": "amount"},
            {"kind": "metric", "name": "orders", "title": "Orders by status", "object_type_id": order, "group_by": "status"},
            {"kind": "metric", "name": "cities", "title": "Cities", "object_type_id": customer, "aggregate": "count_distinct", "property": "city"},
            {"kind": "rule", "name": "quiet", "title": "Customers without orders", "object_type_id": customer,
             "conditions": [{"link_type_id": link, "op": "is_empty"}]},
            {"kind": "metric", "name": "per_order", "title": "Average order", "object_type_id": order, "aggregate": "sum", "property": "amount",
             "over": "orders"}):
        c.call("PUT", "measures", body)
    c.call("PUT", "action-types", {"name": "chase", "title": "Chase the customer", "object_type_id": customer,
                                   "checks": [{"property": "city", "op": "is_set", "message": "Fill in the city"}],
                                   "edits": [{"op": "set_property", "property": "chased_on", "special": "today"}]})
    c.call("POST", "automations", {"rule": "quiet", "action": "chase", "parameters": {}})
    return c


def _numbers(w):
    return {m["name"]: m["result"]["value"] for m in w.get("measures")["items"]}


def _state(w):
    with w.dg.rt.engine.connect() as conn:
        return {t.name: sorted(map(repr, conn.execute(sa.select(t).where(t.c.workspace_id == w.ws)).all()))
                for t in (T.objects, T.links, T.assertions, T.records, T.files, T.review_tasks, T.object_versions)}


@pytest.mark.parametrize("name", ["orders.csv", "more.csv", "customers.csv"])
def test_the_preview_changes_nothing_and_says_what_the_delete_then_does(w, name):
    before, numbers, had = _state(w), _numbers(w), w.get("graph/stats")
    seen = w.get(f"files/{w.files[name]}/impact")
    assert _state(w) == before
    w.call("DELETE", f"files/{w.files[name]}")
    now = _numbers(w)
    assert seen["measured"] and seen["measures_not_checked"] == 0
    listed = {m["name"]: m for m in seen["measures"]}
    for m in listed.values():
        assert (m["before"], m["after"]) == (numbers[m["name"]], now[m["name"]]) and m["moved"] == (m["before"] != m["after"] or m["groups_changed"] > 0)
    assert all(numbers[n] == now[n] for n in numbers.keys() - listed.keys())  # nothing moved that was not listed
    assert any(m["moved"] for m in listed.values()) and had is not None


def test_objects_that_another_file_also_holds_stay(w):
    found = w.get(f"files/{w.files['orders.csv']}/impact")
    assert found["objects"][0] == {"type": "Order", "removed": 2, "changed": 0, "unchanged": 1}  # O3 is in more.csv too, which is newer
    assert found["links_removed"] == 2
    total = next(m for m in found["measures"] if m["name"] == "total")
    assert (total["before"], total["after"]) == (250, 100)


def test_only_an_owner_can_try_a_delete_and_only_here(w):
    editor = w.dg.new_user("ed@example.com")
    w.call("POST", "members", {"email": "ed@example.com", "role": "editor"})
    path = f"files/{w.files['orders.csv']}/impact"
    assert editor.get(f"/api/dg/workspaces/{w.ws}/{path}", headers=H).status_code == 403
    other = w.dg.workspace("Other")
    assert w.c.get(f"/api/dg/workspaces/{other}/{path}", headers=H).status_code == 404
    assert w.c.get(f"/api/dg/workspaces/{other}/ontology/types/{w.types['Order']['id']}/usage", headers=H).status_code == 404


def test_a_very_large_file_is_not_tried_out(w, monkeypatch):
    monkeypatch.setattr(impact, "MAX_VALUES", 3)
    found = w.get(f"files/{w.files['orders.csv']}/impact")
    assert found["measured"] is False and "too many" in found["note"]


def test_a_preview_steps_aside_for_a_real_change(w):
    engine = w.dg.rt.engine
    if engine.dialect.name != "postgresql":
        pytest.skip("SQLite locks the whole database, and its own timeout is much longer")
    with engine.begin() as conn:
        conn.execute(T.objects.update().where(T.objects.c.workspace_id == w.ws).values(updated_at=T.now()))
        w.call("GET", f"files/{w.files['orders.csv']}/impact", status=409)
    assert w.get(f"files/{w.files['orders.csv']}/impact")["measured"]


def _uses(found, prop):
    return {u["title"]: r["how"] for u in found["used_by"] for r in u["reads"] if r["property"] == prop}


def test_usage_names_every_definition_and_every_column(w):
    order = w.get(f"ontology/types/{w.types['Order']['id']}/usage")
    assert {(r["filename"], r["column"]) for r in order["fed_by"] if r["property"] == "amount"} == {
        ("orders.csv", "amount"), ("more.csv", "amount")}
    assert _uses(order, "amount") == {"Total ordered": "adds it up", "Average order": "adds it up"}
    assert _uses(order, "status") == {"Orders by status": "groups by it"}
    assert _uses(order, None) == {"Average order": "through Orders by status", "Customers without orders": "a condition on links",
                                  "Customers without orders, then Chase the customer": "through its rule or action"}
    customer = w.get(f"ontology/types/{w.types['Customer']['id']}/usage")
    assert {r["filename"] for r in customer["fed_by"] if r["property"] == "customerId"} == {"customers.csv", "orders.csv", "more.csv"}
    assert _uses(customer, "city") == {"Cities": "counts its different values", "Chase the customer": "a check",
                                       "Customers without orders, then Chase the customer": "through its rule or action"}
    assert _uses(customer, "chased_on")["Chase the customer"] == "changes it"
    w.call("DELETE", f"files/{w.files['orders.csv']}")
    again = w.get(f"ontology/types/{w.types['Order']['id']}/usage")
    assert {r["filename"] for r in again["fed_by"]} == {"more.csv"}


def test_usage_goes_through_an_interface(w):
    w.call("PUT", "ontology/interfaces", {"name": "Place", "properties": [{"name": "town"}], "implementations": [
        {"object_type_id": w.types["Customer"]["id"], "properties": {"town": "city"}}]})
    iid = w.get("ontology")["interfaces"][0]["id"]
    w.call("PUT", "measures", {"kind": "metric", "name": "towns", "title": "By town", "object_type_id": iid, "group_by": "town"})
    found = _uses(w.get(f"ontology/types/{w.types['Customer']['id']}/usage"), "city")
    assert found["Place"] == "as town" and found["By town"] == "groups by it"


def test_an_agent_can_ask_what_uses_a_property(w):
    out, failed = _mcp(w)("datagram_usage", type="order", property="amount")
    assert not failed and [u["title"] for u in out["used_by"]] == ["Average order", "Total ordered"]
    assert {r["property"] for r in out["fed_by"]} == {"amount"}
    assert _mcp(w)("datagram_usage", type="Order", property="nope")[1] and _mcp(w)("datagram_usage", type="Nope")[1]


def test_an_older_database_gets_the_index_that_deletes_need(dg):
    engine = dg.rt.engine
    T.assert_record.drop(engine)
    T.migrate(engine)
    assert "ix_assert_record" in {i["name"] for i in sa.inspect(engine).get_indexes("source_assertions")}
    T.migrate(engine)


def test_only_owners_see_which_requests_are_automatic(w):
    viewer = w.member("v@example.com", "viewer")
    path = f"ontology/types/{w.types['Customer']['id']}/usage"
    assert "automation" in {u["kind"] for u in w.get(path)["used_by"]}
    assert {u["kind"] for u in w.get(path, viewer)["used_by"]} == {"rule", "metric", "action"}
    assert "automation" not in {u["kind"] for u in _mcp(w)("datagram_usage", type="Customer")[0]["used_by"]}


def test_a_metric_whose_groups_move_is_shown_though_its_total_stays(w):
    w.call("PUT", "measures", {"kind": "metric", "name": "by_city", "title": "By city", "object_type_id": w.types["Customer"]["id"],
                               "group_by": "city"})
    w.dg.upload(w.ws, [("moved.csv", b"customer_id,name,city\nC1,Asha Traders,Nashik\n")])
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "moved.csv")
    seen = next(m for m in w.get(f"files/{fid}/impact")["measures"] if m["name"] == "by_city")
    assert (seen["before"], seen["after"], seen["groups_changed"], seen["moved"]) == (2, 2, 2, True)


def test_another_site_cannot_start_a_preview(w):
    url = f"/api/dg/workspaces/{w.ws}/files/{w.files['orders.csv']}/impact"
    assert w.c.get(url, headers={"sec-fetch-site": "cross-site"}).status_code == 403
    assert w.c.get(url, headers={"sec-fetch-site": "same-origin"}).status_code == 200


def test_a_group_beyond_the_ones_shown_still_counts_as_moved(w, monkeypatch):
    w.call("PUT", "measures", {"kind": "metric", "name": "by_city", "title": "By city", "object_type_id": w.types["Customer"]["id"],
                               "group_by": "city"})
    w.dg.upload(w.ws, [("moved.csv", b"customer_id,name,city\nC1,Asha Traders,Nashik\n")])
    fid = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "moved.csv")
    monkeypatch.setattr(M, "MAX_GROUPS", 1)
    seen = next(m for m in w.get(f"files/{fid}/impact")["measures"] if m["name"] == "by_city")
    assert seen["groups_changed"] == 2 and seen["moved"]


def test_a_row_of_a_table_can_move_while_its_cells_stay():
    from dragdata.datagram.impact import _moved
    def of(row):
        return {"name": "m", "title": "m", "before": 5, "problem": None, "groups": {("groups", "A"): row, ("columns", "X"): 0, ("cell", "A", "X"): 0}}
    got = _moved(of(5), of(3))
    assert got["moved"] and got["groups_changed"] == 1 and not _moved(of(5), of(5))["moved"]
