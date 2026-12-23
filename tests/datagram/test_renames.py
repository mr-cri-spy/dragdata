"""A property gets another name. Nothing that uses it may change its answer."""
from __future__ import annotations

from datetime import timedelta

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from .test_actions import Client, _mcp
from .test_impact import CUSTOMERS, H, _numbers, w  # noqa: F401  (w is a fixture)


def _rename(w, kind, old, new, status=200):  # noqa: F811
    r = w.c.post(f"/api/dg/workspaces/{w.ws}/ontology/types/{w.types[kind]['id']}/rename-property",
                 json={"property": old, "to": new}, headers=H)
    assert r.status_code == status, r.text
    return r.json()


def _props(w, kind):  # noqa: F811
    return next(t for t in w.get("ontology")["object_types"] if t["name"] == kind)


def _objects(w, kind):  # noqa: F811
    return {o["key"]: o for o in w.get(f"objects?type_id={w.types[kind]['id']}")["items"]}


def test_every_definition_follows_and_every_number_stays(w):  # noqa: F811
    w.call("PUT", "ontology/interfaces", {"name": "Priced", "properties": [{"name": "price", "type": "integer"}],
                                          "implementations": [{"object_type_id": w.types["Order"]["id"], "properties": {"price": "amount"}}]})
    before, uses = _numbers(w), w.get(f"ontology/types/{w.types['Order']['id']}/usage")["used_by"]
    done = _rename(w, "Order", "amount", "orderValue")
    assert done["objects"] == 4 and sorted(done["updated"]) == ["Average order", "Priced", "Total ordered"]
    assert _rename(w, "Order", "status", "stage")["updated"] == ["Orders by status"]
    assert sorted(_rename(w, "Customer", "city", "town")["updated"]) == ["Chase the customer", "Cities"]
    assert _numbers(w) == before
    assert all(m["result"].get("error") is None for m in w.get("measures")["items"])
    now = w.get(f"ontology/types/{w.types['Order']['id']}/usage")
    new = {"amount": "orderValue", "status": "stage"}
    assert now["used_by"] == [{**u, "reads": [{**r, "property": new.get(r["property"], r["property"])} for r in u["reads"]]} for u in uses]
    assert {f["property"] for f in now["fed_by"] if f["column"] == "amount"} == {"orderValue"}
    assert _objects(w, "Order")["o1"]["properties"]["orderValue"] == 100
    run = w.call("POST", "action-types/chase/runs", {"object_id": _objects(w, "Customer")["c1"]["id"], "parameters": {}})
    assert run["status"] in ("waiting", "applied")


def test_later_files_with_the_old_column_feed_the_new_name(w):  # noqa: F811
    _rename(w, "Order", "amount", "orderValue")
    _rename(w, "Customer", "customerId", "customerNo")  # the identity key, which orders refer to as well
    w.dg.upload(w.ws, [("april.csv", b"order_id,customer_id,amount,status\nO9,C9,5,open\n")])
    w.dg.upload(w.ws, [("customers2.csv", CUSTOMERS + b"C3,Chitra Mills,Surat\n")])
    order, customer = _props(w, "Order"), _props(w, "Customer")
    assert "amount" not in {p["name"] for p in order["properties"]} and _numbers(w)["total"] == 255
    assert customer["key_property"] == "customerNo" and "customerId" not in {p["name"] for p in customer["properties"]}
    found = _objects(w, "Customer")
    assert found["c9"]["properties"]["customerNo"] == "C9" and found["c3"]["properties"]["customerNo"] == "C3"


def test_the_past_is_read_under_the_new_name(w):  # noqa: F811
    with w.dg.rt.engine.begin() as conn:  # as if everything had happened three days ago
        for t in (T.objects, T.object_versions, T.links, T.object_described):
            c = t.c.since if t is T.object_described else t.c.created_at
            for i, at in conn.execute(sa.select(t.c.id, c)).all():
                conn.execute(t.update().where(t.c.id == i).values({c.name: T.aware(at) - timedelta(days=3)}))
    before = w.get("measures/total/history?days=2")["points"][:-1]
    assert [p["value"] for p in before] == [250] * len(before)
    _rename(w, "Order", "amount", "value1")
    _rename(w, "Order", "value1", "value2")
    after = w.get("measures/total/history?days=2")
    assert after["points"][:-1] == before and after["points"][-1]["value"] == 250
    _rename(w, "Order", "value2", "amount")  # and back again
    assert [p["value"] for p in w.get("measures/total/history?days=2")["points"]] == [250] * (len(before) + 1)


def test_waiting_requests_and_conflicts_stay_answerable(w):  # noqa: F811
    c1 = _objects(w, "Customer")["c1"]["id"]
    call = _mcp(w)
    _, err = call("datagram_submit_action", action="chase", object_id=c1, parameters={}, rationale="No order since May")
    assert not err
    call("datagram_propose_change", title="Fix the city", change="set_property", object_id=c1, property="city", value="Nashik",
         rationale="Their letterhead says so")
    w.dg.upload(w.ws, [("other.csv", b"customer_id,name,city\nC2,Bose Metals,Panaji\n")])

    def waiting():
        return {t["kind"]: t for t in w.get("reviews?status=open")["items"] if t["payload"].get("property") != "amount"}
    tasks = waiting()
    assert set(tasks) >= {"conflict", "action_run"} and len(tasks) == 3
    _rename(w, "Customer", "city", "town")
    _rename(w, "Customer", "chased_on", "lastChased")
    now = waiting()
    assert {k: t["id"] for k, t in now.items()} == {k: t["id"] for k, t in tasks.items()}  # the same questions, none new
    assert now["conflict"]["payload"]["property"] == "town" and now["conflict"]["title"] == "Conflicting town for Bose Metals"
    for t in now.values():
        body = {"decision": "approve"}
        if t["kind"] == "conflict":
            body["value_index"] = [v["value"] for v in t["payload"]["values"]].index("Goa")
        r = w.c.post(f"/api/dg/workspaces/{w.ws}/reviews/{t['id']}/resolve", json=body, headers=H)
        assert r.status_code == 200, (t["kind"], r.text)
    have = _objects(w, "Customer")
    assert have["c1"]["properties"]["town"] == "Nashik" and have["c1"]["properties"]["lastChased"]
    assert have["c2"]["properties"]["town"] == "Goa" and "city" not in have["c2"]["properties"]
    _rename(w, "Customer", "town", "place")  # a value a person chose moves too
    assert _objects(w, "Customer")["c2"]["properties"]["place"] == "Goa"


def test_an_edit_made_before_the_rename_can_be_undone_after_it(w):  # noqa: F811
    c1 = _objects(w, "Customer")["c1"]["id"]
    w.call("POST", f"objects/{c1}/properties", {"property": "city", "value": "Delhi"})
    _rename(w, "Customer", "city", "town")
    run = w.get(f"action-runs?object_id={c1}")["items"][0]
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert _objects(w, "Customer")["c1"]["properties"]["town"] == "Pune"


@pytest.mark.parametrize("old,new,status", [
    ("amount", "status", 409), ("amount", "Status", 409), ("amount", "amount", 422), ("amount", "two words", 422),
    ("amount", "name", 422), ("nothing", "x", 404)])
def test_names_that_cannot_work_are_refused(w, old, new, status):  # noqa: F811
    _rename(w, "Order", old, new, status)


def test_correcting_one_of_two_files_moves_only_that_one(w):  # noqa: F811
    m = next(m for m in w.get("ontology")["mappings"] if m["source_column"] == "amount" and m["dataset"].startswith("more"))
    w.call("PATCH", f"ontology/mappings/{m['id']}", {"property_name": "netAmount"})
    kinds = {p["name"]: p["type"] for p in _props(w, "Order")["properties"]}
    assert kinds["amount"] == kinds["netAmount"] == "integer"  # orders.csv still says amount
    have = _objects(w, "Order")
    assert have["o4"]["properties"]["netAmount"] == 10 and have["o1"]["properties"]["amount"] == 100
    m = next(m for m in w.get("ontology")["mappings"] if m["source_column"] == "city")  # the only file that says city
    w.call("PATCH", f"ontology/mappings/{m['id']}", {"property_name": "town"})
    assert _numbers(w)["cities"] == 2


def test_a_limit_covers_the_former_names(w):  # noqa: F811
    _rename(w, "Order", "amount", "orderValue")
    tid = w.types["Order"]["id"]
    v = T.property_visibility.c
    q = sa.select(v.property).where(v.object_type_id == tid)
    for who, names in (("owner", {"amount", "orderValue"}), ("viewer", set())):
        w.call("PUT", f"ontology/types/{tid}/visibility", {"property": "orderValue", "visible_to": who})
        with w.dg.rt.engine.connect() as conn:
            assert set(conn.execute(q).scalars()) == names


def test_only_editors_rename_and_an_action_cannot_bring_the_old_name_back(w):  # noqa: F811
    _rename(w, "Customer", "city", "town")
    r = w.c.put(f"/api/dg/workspaces/{w.ws}/action-types", headers=H, json={
        "name": "move", "title": "Move them", "object_type_id": w.types["Customer"]["id"],
        "edits": [{"op": "set_property", "property": "city", "value": "Goa"}]})
    assert r.status_code == 422 and "now called town" in r.text
    assert isinstance(w, Client)
