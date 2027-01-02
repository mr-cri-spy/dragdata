"""Actions that delete a record, remove a link, or create a record without starting from an object."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from .conftest import says
from .test_actions import _mcp
from .test_creating_actions import INVOICES, _all, _made
from .test_creating_actions import w as _w
from .test_interface_links import w as _p

w, p = pytest.fixture(_w.__wrapped__ if hasattr(_w, "__wrapped__") else _w), pytest.fixture(_p.__wrapped__ if hasattr(_p, "__wrapped__") else _p)


def _define(w, name, edits, status=200, **over):
    return w.call("PUT", "action-types", {"name": name, "title": name.replace("_", " ").capitalize(), "object_type_id": over.pop("object_type_id", None) or w.type_id,
                                          "requires_approval": False, "edits": edits, **over}, status)


def _run(w, name, oid=None, status=200, client=None, **parameters):
    return w.call("POST", f"action-types/{name}/runs", {"object_id": oid, "parameters": parameters}, status, client)


def _undo(w, run, status=200):
    return w.call("POST", f"action-runs/{run.get('run_id') or run['id']}/undo", status=status)


def _near(w, oid):
    return {n["id"] for n in w.get(f"graph/neighbors/{oid}")["nodes"]} - {oid}


def _unlink(w, status=200, **over):
    return _define(w, "take_off", [{"op": "remove_link", "link_type_id": w.link, "parameter": "invoice"}], status, **{
        "parameters": [{"name": "invoice", "type": "object", "object_type_id": w.inv}], **over})


def _resolve(w, decision="approve", status=200):
    task = next(t for t in w.get("reviews")["items"] if t["kind"] == "action_run")
    return w.call("POST", f"reviews/{task['id']}/resolve", {"decision": decision}, status)


# --------------------------------------------------------------------------- deleting
def test_a_deleted_object_is_gone_with_its_links_and_undo_brings_all_of_it_back(w):
    _define(w, "drop", [{"op": "set_property", "property": "why", "value": "left"}, {"op": "delete_object"}])
    c1, before = w.ids["C1"], w.obj("C1")
    run = _run(w, "drop", c1)
    assert {o["key"] for o in _all(w, "Customer")} == {"c2", "c3"} and _near(w, w.ids["I1"]) == set()
    gone = w.obj("C1")
    assert gone["object"]["status"] == "deleted" and gone["object"]["properties"] == {} and gone["links"] == []
    assert gone["object"]["title"] == "Asha Traders" and gone["versions"][0]["reason"].startswith("deleted by")
    assert "not found" in _run(w, "drop", c1, 404)["detail"]
    _undo(w, run)
    back = w.obj("C1")
    assert back["object"]["properties"] == before["object"]["properties"] and _near(w, w.ids["I1"]) == {c1}
    _undo(w, run, 409)


def test_a_file_does_not_bring_it_back_and_an_undo_shows_what_the_file_says_by_then(w):
    done = w.call("POST", f"objects/{w.ids['C1']}/delete")
    w.dg.upload(w.ws, [("customers.csv", b"customer_id,name,city,credit_limit\nC1,Asha Traders,Nashik,5000\nC2,Asha Trader,Pune,7000\n")])
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI5,C1,500,open\nI1,C1,100,open\n")])
    assert {o["key"] for o in _all(w, "Customer")} == {"c2"}
    i5 = next(o["id"] for o in _all(w, "Invoice") if o["key"] == "i5")
    assert _near(w, i5) == set() and w.obj("C1")["object"]["properties"] == {}
    _undo(w, done)
    assert w.props("C1")["city"] == "Nashik" and _near(w, i5) == {w.ids["C1"]} == _near(w, w.ids["I1"])


def test_an_object_that_no_file_holds_by_then_stays_hidden_after_the_undo(w):
    done = w.call("POST", f"objects/{w.ids['I1']}/delete")
    f = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "invoices.csv")
    w.call("DELETE", f"files/{f}")
    _undo(w, done)
    assert w.obj("I1")["object"]["status"] == "retired"


def test_a_record_that_others_only_mention_comes_back_too(w):
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI8,C99,10,open\n")])
    c99 = next(o["id"] for o in _all(w, "Customer") if o["key"] == "c99")
    done = w.call("POST", f"objects/{c99}/delete")
    assert "c99" not in {o["key"] for o in _all(w, "Customer")}
    _undo(w, done)
    assert w.get(f"objects/{c99}")["object"]["status"] == "active" and len(_near(w, c99)) == 1


def test_two_deleted_ends_come_back_one_by_one(w):
    one, two = (w.call("POST", f"objects/{w.ids[k]}/delete") for k in ("C1", "I1"))
    _undo(w, one)
    assert w.obj("C1")["links"] == []
    _undo(w, two)
    assert _near(w, w.ids["C1"]) == {w.ids["I1"]}


def test_the_number_of_a_deleted_record_cannot_be_given_out_again(w):
    _define(w, "bill", [{"op": "create_object", "object_type_id": w.inv, "link_type_id": w.link, "key": "number"}],
            parameters=[{"name": "number"}])
    w.call("POST", f"objects/{w.ids['I1']}/delete")
    assert "was deleted" in _run(w, "bill", w.ids["C2"], 409, number="I1")["detail"]


def test_the_past_still_shows_a_deleted_object(w):
    from datetime import timedelta
    now = T.now()
    with w.dg.rt.engine.begin() as conn:  # as if it was all loaded two days ago
        for t in (T.objects, T.links):
            conn.execute(t.update().values(created_at=now - timedelta(days=2), updated_at=now - timedelta(days=2)))
    w.call("POST", f"objects/{w.ids['C1']}/delete")
    day = (now - timedelta(days=1)).isoformat().replace("+", "%2B")
    then, today = w.get(f"graph?as_of={day}"), w.get("graph")
    assert w.ids["C1"] in {n["id"] for n in then["nodes"]} and w.ids["C1"] not in {n["id"] for n in today["nodes"]}
    assert len(then["edges"]) == len(today["edges"]) + 1


def test_an_action_that_deletes_cannot_also_link(w):
    r = _define(w, "drop", [{"op": "delete_object"}, {"op": "add_link", "name": "next to", "parameter": "other"}], 422,
                parameters=[{"name": "other", "type": "object"}])
    assert "cannot" in str(r) or "not link" in str(r)


def test_what_datagram_fills_in_itself_cannot_be_deleted(w):
    w.dg.upload(w.ws, [("note.txt", b"A note about nothing.")])
    doc = _all(w, "Document")[0]
    assert "itself" in w.call("POST", f"objects/{doc['id']}/delete", status=422)["detail"]
    assert "itself" in _define(w, "drop", [{"op": "delete_object"}], 422, object_type_id=doc["type_id"])["detail"]


def test_an_agent_can_only_ask_to_delete(w):
    _define(w, "drop", [{"op": "delete_object"}])
    call = _mcp(w)
    listed, _ = call("datagram_actions")
    assert listed["actions"][0]["deletes"] == "the object it is run on"
    out, err = call("datagram_submit_action", action="drop", object_id=w.ids["C3"], rationale="It has no invoices at all")
    assert not err and out["status"] == "waiting" and w.obj("C3")["object"]["status"] == "active"
    _resolve(w)
    assert w.obj("C3")["object"]["status"] == "deleted"


def test_one_action_deletes_every_explored_object(w):
    _define(w, "drop", [{"op": "delete_object"}], object_type_id=w.inv)
    explored = {"steps": [{"object_type_id": w.inv, "conditions": [{"property": "status", "op": "eq", "value": "paid"}]}]}
    plan = w.call("POST", "explore/actions/drop/plan", {"explored": explored})
    assert plan["deletes"] and [x["title"] for x in plan["will"]] == ["I2"]
    w.call("POST", "explore/actions/drop/runs", {"explored": explored, "shown": plan["shown"], "together": "all-of-them-1"})
    assert {o["key"] for o in _all(w, "Invoice")} == {"i1"}
    w.call("POST", "action-runs/undo", {"together": "all-of-them-1"})
    assert {o["key"] for o in _all(w, "Invoice")} == {"i1", "i2"}


# --------------------------------------------------------------------------- removing a link
def test_a_removed_link_stays_removed_when_the_file_is_loaded_again(w):
    _unlink(w)
    run = _run(w, "take_off", w.ids["C1"], invoice=w.ids["I1"])
    assert _near(w, w.ids["I1"]) == set()
    w.dg.upload(w.ws, [("invoices.csv", INVOICES.replace(b"100", b"150"))])
    assert _near(w, w.ids["I1"]) == set() and w.props("I1")["amount"] == 150
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI1,C1,150,open\n")])
    assert _near(w, w.ids["I1"]) == set()
    _undo(w, run)
    assert _near(w, w.ids["I1"]) == {w.ids["C1"]}


def test_a_link_that_nothing_states_by_then_does_not_come_back(w):
    lid = w.obj("C1")["links"][0]["id"]
    done = w.call("POST", f"links/{lid}/remove")
    w.dg.upload(w.ws, [("invoices.csv", INVOICES.replace(b"I1,C1", b"I1,C3"))])
    _undo(w, done)
    assert _near(w, w.ids["I1"]) == {w.ids["C3"]} and w.obj("C1")["links"] == []


def test_a_link_that_is_not_there_is_refused_when_asked_and_when_approved(w):
    _unlink(w)
    assert "do not have this link" in _run(w, "take_off", w.ids["C1"], 409, invoice=w.ids["I2"])["detail"]
    _unlink(w, requires_approval=True)
    _run(w, "take_off", w.ids["C1"], invoice=w.ids["I1"])
    w.call("POST", f"links/{w.obj('C1')['links'][0]['id']}/remove")
    assert "do not have this link" in _resolve(w, status=409)["detail"]


def test_undo_is_refused_once_the_link_was_added_again_or_its_place_was_taken(w):
    lid = w.obj("C1")["links"][0]["id"]
    done = w.call("POST", f"links/{lid}/remove")
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.links.update().where(T.links.c.id == lid).values(status="active"))
    assert "added again" in _undo(w, done, 409)["detail"]


def test_a_removed_link_moves_with_a_merge_and_the_undo_still_works(w):
    done = w.call("POST", f"links/{w.obj('C1')['links'][0]['id']}/remove")
    merged = w.call("POST", f"objects/{w.ids['C3']}/merge", {"other_id": w.ids["C1"]})
    assert w.obj("C3")["links"] == []
    w.call("POST", f"merges/{merged['merge_id']}/undo")
    assert w.obj("C1")["links"] == []
    _undo(w, done)
    assert _near(w, w.ids["C1"]) == {w.ids["I1"]}


# --------------------------------------------------------------------------- creating without an object
def _new(w, status=200, **over):
    return _define(w, "new_customer", over.pop("edits", None) or [
        {"op": "create_object", "object_type_id": w.type_id, "key": "number", "values": [
            {"property": "name", "parameter": "called"}, {"property": "city", "value": "Pune"}]},
        {"op": "add_link", "name": "guaranteed by", "parameter": "by"}], status, **{
        "starts_from": "nothing", "parameters": [{"name": "number"}, {"name": "called"}, {"name": "by", "type": "object", "required": False}],
        "checks": [{"parameter": "called", "op": "ne", "value": "Test", "message": "Give a real name"}], **over})


def test_an_action_can_start_from_nothing(w):
    _new(w)
    assert "real name" in _run(w, "new_customer", status=409, number="C7", called="test")["detail"]
    assert "not run on an object" in _run(w, "new_customer", w.ids["C1"], 422, number="C7", called="New")["detail"]
    run = _run(w, "new_customer", number="C7", called="Chitra Stores", by=w.ids["C1"])
    oid = _made(run)
    seen = w.get(f"objects/{oid}")["object"]
    assert run["object_id"] == oid and seen["title"] == "Chitra Stores" and seen["properties"]["city"] == "Pune"
    assert _near(w, oid) == {w.ids["C1"]}
    assert "already exists" in _run(w, "new_customer", status=409, number="C7", called="Again")["detail"]
    # It is not offered on the objects that exist.
    assert w.get(f"action-types?object_type_id={w.type_id}")["items"] == []
    _undo(w, run)
    assert "c7" not in {o["key"] for o in _all(w, "Customer")}


def test_an_agent_asks_for_a_new_record_and_the_same_request_is_kept_once(w):
    _new(w)
    call = _mcp(w)
    assert call("datagram_actions")[0]["actions"][0]["needs_object"] is False
    ask = {"action": "new_customer", "parameters": {"number": "C8", "called": "Dev & Co"}, "rationale": "Asked for by phone today"}
    first, _ = call("datagram_submit_action", **ask)
    again, _ = call("datagram_submit_action", **ask)
    assert first["created"] and not again["created"] and first["run_id"] == again["run_id"]
    _resolve(w)
    made = next(o for o in _all(w, "Customer") if o["key"] == "c8")
    assert [r["id"] for r in w.get(f"action-runs?object_id={made['id']}")["items"]] == [first["run_id"]]


@pytest.mark.parametrize("over", [
    {"checks": [{"property": "city", "op": "is_set", "message": "No city"}]},
    {"edits": [{"op": "set_property", "property": "city", "value": "Pune"}]},
    {"edits": [{"op": "create_object", "new_type": "Thing"}]}])
def test_a_definition_from_nothing_that_needs_an_object_is_refused(w, over):
    _new(w, 422, **over)


def test_a_rule_cannot_ask_for_an_action_that_starts_from_nothing(w):
    _new(w)
    w.call("PUT", "measures", {"kind": "rule", "name": "rich", "title": "Rich", "object_type_id": w.type_id,
                               "conditions": [{"property": "creditLimit", "op": "gt", "value": 6000}]})
    r = w.call("POST", "automations", {"rule": "rich", "action": "new_customer", "parameters": {"number": "1", "called": "x"}}, 422)
    assert "about objects" in r["detail"]


# --------------------------------------------------------------------------- the same through an interface
def test_an_interface_creates_and_deletes_records_of_the_type_that_is_chosen(p):
    _define(p, "new_party", [{"op": "create_object", "object_type_id": p.party, "key": "number", "values": [
        {"property": "name", "parameter": "called"}]}], object_type_id=p.party, starts_from="nothing",
        parameters=[{"name": "number"}, {"name": "called"}])
    _define(p, "drop_party", [{"op": "delete_object"}], object_type_id=p.party)
    listed = {a["name"]: a for a in p.get("action-types")["items"]}
    assert sorted(listed["new_party"]["applies_to_names"]) == ["Customer", "Supplier"] and listed["drop_party"]["deletes"]
    assert "Customer, Supplier" in _run(p, "new_party", status=422, number="S9", called="Esha")["detail"]
    schema = next(a for a in _mcp(p)("datagram_actions")[0]["actions"] if a["name"] == "new_party")["input_schema"]
    assert "_type" in schema["required"] and sorted(schema["properties"]["_type"]["enum"]) == ["Customer", "Supplier"]
    run = _run(p, "new_party", number="S9", called="Esha", _type="Supplier")
    seen = p.get(f"objects/{_made(run)}")["object"]
    assert (seen["type"], seen["title"], run["parameters"]["_type"]) == ("Supplier", "Esha", "Supplier")
    _run(p, "drop_party", _made(run))
    assert p.get(f"objects/{_made(run)}")["object"]["status"] == "deleted"


def test_an_interface_action_from_nothing_can_wait_for_approval(p):
    _define(p, "new_party", [{"op": "create_object", "object_type_id": p.party, "key": "number", "values": [
        {"property": "name", "parameter": "called"}]}], object_type_id=p.party, starts_from="nothing", requires_approval=True,
        parameters=[{"name": "number"}, {"name": "called"}])
    assert _run(p, "new_party", number="S9", called="Esha", _type="Supplier")["object_id"] is None
    _resolve(p)
    assert "s9" in {o["key"] for o in _all(p, "Supplier")}


def test_an_action_on_an_interface_removes_the_link_each_type_has(p):
    _define(p, "take_off", [{"op": "remove_link", "link_type_id": "documents", "parameter": "document"}], object_type_id=p.party,
            parameters=[{"name": "document", "type": "object"}])
    for near, far in (("C1", "I1"), ("S1", "B1")):
        run = _run(p, "take_off", p.ids[near], document=p.ids[far])
        assert p.ids[far] not in _near(p, p.ids[near])
        _undo(p, run)
        assert p.ids[far] in _near(p, p.ids[near])
    assert "do not have this link" in _run(p, "take_off", p.ids["S1"], 409, document=p.ids["I1"])["detail"]


def test_what_uses_a_type_names_these_actions(w):
    _define(w, "drop", [{"op": "delete_object"}])
    _unlink(w, parameters=[{"name": "invoice", "type": "object"}])
    how = {r["how"] for t in (w.type_id, w.inv) for u in w.get(f"ontology/types/{t}/usage")["used_by"] for r in u["reads"]}
    assert {"deletes one", "removes links to it"} <= how


def test_a_webhook_is_told(w):
    from dragdata.datagram import webhooks as W
    got = []
    keep, W.queue = W.queue, lambda conn, ws, hook, event, data: got.append(data)
    try:
        with w.dg.rt.engine.begin() as conn:
            conn.execute(T.webhooks.insert().values(id="wh_1", workspace_id=w.ws, name="x", url="https://example.com", events=["action.applied"],
                                                    ciphertext="", active=True, created_by=None, created_at=T.now()))
        w.call("POST", f"links/{w.obj('C1')['links'][0]['id']}/remove")
        w.call("POST", f"objects/{w.ids['C1']}/delete")
    finally:
        W.queue = keep
    assert [c["op"] for d in got for c in d["changes"]] == ["remove_link", "delete_object"] and got[1]["object"]["title"] == "Asha Traders"


def test_nothing_is_left_active_on_a_deleted_object(w):
    w.call("POST", f"objects/{w.ids['C1']}/delete")
    lk = T.links.c
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(lk.status).where(sa.or_(lk.source_id == w.ids["C1"], lk.target_id == w.ids["C1"]))).scalars().all() == ["dormant"]


def test_the_request_and_the_history_name_the_chosen_record(w):
    _unlink(w, requires_approval=True)
    _run(w, "take_off", w.ids["C1"], invoice=w.ids["I1"])
    task = next(t for t in w.get("reviews")["items"] if t["kind"] == "action_run")
    named = {w.ids["I1"]: w.obj("I1")["object"]["title"]}
    assert task["names"] == named == w.get("action-runs")["items"][0]["names"]


def test_an_editor_who_cannot_see_a_property_can_still_do_both(w):
    editor = w.member("e@example.com", "editor")
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "creditLimit", "visible_to": "owner"})
    link = next(x["id"] for x in w.obj("C1")["links"])
    assert not says("5000", w.call("POST", f"links/{link}/remove", client=editor))
    assert not says("5000", w.call("POST", f"objects/{w.ids['C1']}/delete", client=editor))
