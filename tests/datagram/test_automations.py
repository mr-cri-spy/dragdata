"""Rules that ask for an action: once per match, never without a person, withdrawn when no longer true."""
from __future__ import annotations

import time

import pytest
import sqlalchemy as sa

from dragdata.datagram import actions as AX
from dragdata.datagram import automations as AU
from dragdata.datagram import db as T

from .test_actions import CUSTOMERS, Client

ACTION = {"name": "flag_customer", "title": "Flag the customer", "parameters": [{"name": "reason", "type": "text"}],
          "edits": [{"op": "set_property", "property": "flag", "parameter": "reason"}], "requires_approval": False}


class Auto(Client):
    def __init__(self, dg):
        super().__init__(dg)
        self.engine = dg.rt.engine
        self.rule()
        self.call("PUT", "action-types", {**ACTION, "object_type_id": self.type_id})

    def rule(self, op="gte", value=5000, **over):
        self.call("PUT", "measures", {"kind": "rule", "name": "big_limit", "title": "Big limits", "object_type_id": self.type_id,
                                      "conditions": [{"property": "creditLimit", "op": op, "value": value}], **over})

    def body(self, **over):
        return {"rule": "big_limit", "action": "flag_customer", "parameters": {"reason": "large"}, **over}

    def add(self, **over):
        return self.call("POST", "automations", self.body(**over))["id"]

    def check(self):
        with self.engine.begin() as conn:
            AU.wake(conn, self.ws)
        assert AU.check_one(self.engine)
        return self.get("automations")["items"][0]

    def open(self):
        return {r["payload"]["object_id"]: r for r in self.get("reviews")["items"] if r["kind"] == "action_run"}

    def decide(self, key, decision):
        return self.call("POST", f"reviews/{self.open()[self.ids[key]]['id']}/resolve", {"decision": decision})

    def edit(self, key, value):
        self.call("POST", f"objects/{self.ids[key]}/properties", {"property": "creditLimit", "value": value, "note": ""})


@pytest.fixture
def w(dg):
    return Auto(dg)


def test_asks_once_and_a_person_applies_it(w):
    assert w.call("POST", "automations/preview", w.body()) == {"matching": 2, "first": 2}
    assert not w.get("automations")["items"]
    w.add()
    item = w.check()
    assert item["result"]["asked"] == 2 and item["waiting"] == 2
    assert set(w.open()) == {w.ids["C1"], w.ids["C2"]}
    assert "flag" not in w.props("C1")  # even though people may run this action directly
    p = w.open()[w.ids["C1"]]["payload"]
    assert p["via"] == "rule" and p["submitted_by"] == "Rule: Big limits"
    assert w.check()["result"]["asked"] == 0
    w.decide("C1", "approve")
    w.decide("C2", "reject")
    assert w.props("C1")["flag"] == "large" and "flag" not in w.props("C2")
    item = w.check()  # a "no" is an answer: it is not asked again while nothing changed
    assert item["result"]["asked"] == 0 and item["waiting"] == 0


def test_withdrawn_when_no_longer_true_and_asked_again_when_true_again(w):
    w.add()
    w.check()
    w.edit("C1", 10)
    assert w.check()["result"]["withdrawn"] == 1
    assert set(w.open()) == {w.ids["C2"]}
    runs = {r["object_id"]: r["status"] for r in w.get("action-runs")["items"] if r["action_name"] == "flag_customer"}
    assert runs == {w.ids["C1"]: "withdrawn", w.ids["C2"]: "waiting"}
    w.edit("C1", 6000)
    assert w.check()["result"]["asked"] == 1 and w.ids["C1"] in w.open()


def test_a_wide_rule_cannot_flood_the_queue(w, monkeypatch):
    monkeypatch.setattr(AU, "MAX_WAITING", 2)
    w.rule("gte", 0)
    w.add()
    r = w.check()["result"]
    assert (r["matching"], r["asked"], r["held_back"]) == (3, 2, 1)
    assert w.check()["result"]["asked"] == 0
    w.call("POST", f"reviews/{next(iter(w.open().values()))['id']}/resolve", {"decision": "reject"})
    assert w.check()["result"] == {"matching": 3, "asked": 1, "withdrawn": 0, "held_back": 0, "refused": []}


def test_a_refused_object_is_reported_and_retried_after_it_changes(w):
    w.call("PUT", "action-types", {**ACTION, "object_type_id": w.type_id, "checks": [
        {"property": "creditLimit", "op": "lt", "value": 7000, "message": "Too large to flag"}]})
    w.add()
    for asked in (1, 0):
        r = w.check()["result"]
        assert r["asked"] == asked and r["refused"] == [{"reason": "Too large to flag", "objects": 1}]
    w.edit("C2", 6500)
    r = w.check()["result"]
    assert r["asked"] == 1 and r["refused"] == []


def test_problems_are_shown_and_withdraw_nothing(w):
    w.add()
    w.check()
    w.call("DELETE", "measures/big_limit")
    item = w.check()
    assert item["result"] == {"problem": "The rule was deleted"} and item["waiting"] == 2


def test_it_sees_only_what_a_viewer_sees(w):
    w.add()
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "creditLimit", "visible_to": "owner"})
    assert "viewers cannot see" in w.check()["result"]["problem"] and not w.open()
    w.call("POST", "automations/preview", w.body(), 403)


def test_bad_pairs_and_inputs_are_refused(w):
    assert "reason is required" in w.call("POST", "automations", w.body(parameters={}), 422)["detail"]
    w.call("POST", "automations", w.body(rule="nope"), 404)
    w.call("POST", "automations", w.body(action="nope"), 404)
    w.add()
    w.call("POST", "automations", w.body(), 409)
    w.dg.upload(w.ws, [("orders.csv", b"order_id,total\nO1,5\n")])
    other = next(t["id"] for t in w.get("ontology")["object_types"] if t["name"] == "Order")
    w.call("PUT", "action-types", {**ACTION, "name": "flag_order", "object_type_id": other})
    assert "another type" in w.call("POST", "automations", w.body(action="flag_order"), 422)["detail"]


def test_only_owners_and_only_their_workspace(w):
    aid = w.add()
    editor = w.member("ed@example.com", "editor")
    for method, path, body in (("GET", "automations", None), ("POST", "automations", w.body()), ("DELETE", f"automations/{aid}", None),
                               ("PATCH", f"automations/{aid}", {"active": False}), ("POST", f"automations/{aid}/check", None)):
        w.call(method, path, body, 403, editor)
    mine, w.ws = w.ws, w.dg.workspace("Other")
    w.call("DELETE", f"automations/{aid}", status=404)
    w.call("PATCH", f"automations/{aid}", {"active": False}, 404)
    w.ws = mine


def test_pause_resume_and_delete(w):
    aid = w.add()
    w.call("PATCH", f"automations/{aid}", {"active": False})
    w.call("POST", f"automations/{aid}/check", status=409)
    assert AU.check_one(w.engine) is None
    w.call("PATCH", f"automations/{aid}", {"active": True})
    assert AU.check_one(w.engine) == aid and len(w.open()) == 2
    w.call("DELETE", f"automations/{aid}")
    assert len(w.open()) == 2 and w.get("automations")["items"] == []
    w.add()  # the same request is not made twice
    assert w.check()["waiting"] == 2 and len(w.open()) == 2


def test_new_data_wakes_the_rules(w):
    w.add()
    w.check()
    assert AU.check_one(w.engine) is None  # not due for 15 minutes
    w.dg.upload(w.ws, [("more.csv", CUSTOMERS + b"C9,Kaveri Mills,Surat,9000\n")])
    assert AU.check_one(w.engine)
    with w.engine.connect() as conn:
        titles = conn.execute(sa.select(T.review_tasks.c.title).where(T.review_tasks.c.kind == "action_run")).scalars().all()
    assert "Flag the customer: Kaveri Mills" in titles


def test_what_a_rule_read_stays_hidden_afterwards(w):
    """The request says the rule held, which gives away the property it reads."""
    w.add()
    w.check()
    w.decide("C1", "approve")
    viewer, editor = w.member("v@example.com", "viewer"), w.member("e@example.com", "editor")
    waiting = w.open()[w.ids["C2"]]["id"]

    def seen(client):
        return ("Big limits" in str(w.get("reviews?status=all", client)), "Big limits" in str(w.get("action-runs", client)))
    assert seen(viewer) == seen(editor) == (True, True)
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "creditLimit", "visible_to": "owner"})
    assert seen(viewer) == seen(editor) == (False, False) and seen(w.c) == (True, True)
    for page in ("", "/timeline", "/lineage"):
        assert "Big limits" not in str(w.get(f"objects/{w.ids['C1']}{page}", viewer))
    w.call("POST", f"reviews/{waiting}/resolve", {"decision": "approve"}, 403, editor)
    run = next(r["id"] for r in w.get("action-runs")["items"] if r["status"] == "applied")
    w.call("POST", f"action-runs/{run}/undo", {}, 403, editor)
    assert w.props("C1")["flag"] == "large"


def test_a_stale_request_cannot_be_approved(w):
    w.add()
    w.check()
    w.edit("C1", 10)  # and nothing has checked the rule since
    task = w.open()[w.ids["C1"]]["id"]
    assert "no longer matches" in w.call("POST", f"reviews/{task}/resolve", {"decision": "approve"}, 409)["detail"]
    assert "flag" not in w.props("C1") and w.ids["C1"] in w.open()
    w.call("DELETE", "measures/big_limit")  # a deleted rule cannot say it stopped matching
    w.decide("C1", "approve")
    assert w.props("C1")["flag"] == "large"


def test_rules_with_the_same_title_do_not_share_a_request(w):
    w.rule(value=1000, name="lower_limit")
    w.add()
    w.add(rule="lower_limit")
    for _ in range(2):
        assert AU.check_one(w.engine)
    of_c1 = [r for r in w.get("reviews")["items"] if r["payload"].get("object_id") == w.ids["C1"]]
    assert len(of_c1) == 2
    w.edit("C1", 2000)  # only the lower one still matches
    with w.engine.begin() as conn:
        AU.wake(conn, w.ws)
    for _ in range(2):
        assert AU.check_one(w.engine)
    assert w.ids["C1"] in w.open()


def test_one_worker_at_a_time(w, monkeypatch):
    w.add()
    real, during = AU._check, []

    def slow(engine, a, lease):
        with engine.begin() as conn:
            assert AU.wake(conn, w.ws) == 1  # a person asks for a check while this one runs
        during.append(AU.check_one(engine))
        return real(engine, a, lease)
    monkeypatch.setattr(AU, "_check", slow)
    assert AU.check_one(w.engine) and during == [None]
    monkeypatch.setattr(AU, "_check", real)
    assert AU.check_one(w.engine) and AU.check_one(w.engine) is None  # the one asked for meanwhile
    assert len(w.open()) == 2


def test_a_worker_that_lost_its_hold_stops(w, monkeypatch):
    w.add()
    real = AU._check

    def overtaken(engine, a, lease):
        with engine.begin() as conn:
            conn.execute(AU.A.update().values(lease_expires_at=T.now() + AU.EVERY))
        return real(engine, a, lease)
    monkeypatch.setattr(AU, "_check", overtaken)
    assert AU.check_one(w.engine)
    item = w.get("automations")["items"][0]
    assert not w.open() and item["checked_at"] is None


def test_a_check_that_crashes_can_be_repeated_at_once(w, monkeypatch):
    w.add()
    real = AU._check
    monkeypatch.setattr(AU, "_check", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        AU.check_one(w.engine)
    monkeypatch.setattr(AU, "_check", real)
    assert w.check()["result"]["asked"] == 2


def test_rules_run_while_files_keep_coming(w, monkeypatch):
    w.add()
    worker, turns = w.dg.rt.worker, []
    monkeypatch.setattr(worker, "settings", None)

    def busy():
        turns.append(1)
        if len(turns) == 5:
            worker._stop.set()
        return "job"
    monkeypatch.setattr(worker, "run_one", busy)
    worker._run()
    worker._stop.clear()
    assert len(turns) == 5 and len(w.open()) == 2


def test_the_worker_does_it_by_itself(dg):
    c = Client(dg)
    c.call("PUT", "measures", {"kind": "rule", "name": "big_limit", "title": "Big limits", "object_type_id": c.type_id,
                               "conditions": [{"property": "creditLimit", "op": "gte", "value": 5000}]})
    c.call("PUT", "action-types", {**ACTION, "object_type_id": c.type_id})
    c.call("POST", "automations", {"rule": "big_limit", "action": "flag_customer", "parameters": {"reason": "x"}})
    dg.rt.worker.start()
    try:
        until = time.time() + 20
        while time.time() < until and not c.get("automations")["items"][0]["checked_at"]:
            time.sleep(0.1)
    finally:
        dg.rt.worker.stop()
    assert c.get("automations")["items"][0]["waiting"] == 2


def test_too_many_linked_records_is_tried_again_at_every_check(w, monkeypatch):
    w.dg.upload(w.ws, [("invoices.csv", b"invoice_id,customer_id,amount,status\nI1,C1,100,open\nI2,C1,200,open\n")])
    onto = w.get("ontology")
    inv = next(t["id"] for t in onto["object_types"] if t["name"] == "Invoice")
    link = next(lt["id"] for lt in onto["link_types"] if {lt["source_type_id"], lt["target_type_id"]} == {inv, w.type_id})
    w.call("PUT", "action-types", {**ACTION, "object_type_id": w.type_id, "edits": [
        *ACTION["edits"], {"op": "set_linked", "link_type_id": link, "property": "status", "value": "on hold"}]})
    w.add()
    limit = AX.MAX_LINKED
    monkeypatch.setattr(AX, "MAX_LINKED", 1)
    for _ in range(2):
        assert "2 linked records" in w.check()["result"]["refused"][0]["reason"]
    assert w.ids["C1"] not in w.open()
    monkeypatch.setattr(AX, "MAX_LINKED", limit)  # as when some of the links are removed: the customer is the same
    r = w.check()["result"]
    assert r["asked"] == 1 and r["refused"] == [] and w.ids["C1"] in w.open()


def test_an_input_that_stopped_fitting_does_not_keep_old_requests(w):
    w.call("PUT", "action-types", {**ACTION, "object_type_id": w.type_id, "parameters": [
        *ACTION["parameters"], {"name": "like", "type": "object", "object_type_id": w.type_id, "only": [{"property": "city", "op": "is_set"}]}],
        "edits": [*ACTION["edits"], {"op": "add_link", "name": "like", "parameter": "like"}]})
    w.add(parameters={"reason": "large", "like": w.ids["C3"]})
    w.check()
    assert w.ids["C1"] in w.open()
    w.edit("C1", 10)
    w.call("POST", f"objects/{w.ids['C3']}/properties", {"property": "city", "value": None, "note": ""})
    assert "cannot be chosen" in w.check()["result"]["problem"]
    assert set(w.open()) == {w.ids["C2"]}
