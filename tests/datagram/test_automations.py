"""Rules that ask for an action: once per match, never without a person, withdrawn when no longer true."""
from __future__ import annotations

import time

import pytest
import sqlalchemy as sa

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
