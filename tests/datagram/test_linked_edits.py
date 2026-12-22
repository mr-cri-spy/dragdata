"""Actions that also change the records linked to their object: all together, seen first, undone together."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import actions as AX
from dragdata.datagram import db as T
from dragdata.datagram import webhooks as W

from .conftest import H
from .test_actions import Client, _mcp


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", b"invoice_id,customer_id,amount,status\nI1,C1,100,open\nI2,C1,200,paid\n"
                                      b"I3,C1,300,open\nI4,C2,400,open\n")])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    onto = c.get("ontology")
    c.inv = next(t["id"] for t in onto["object_types"] if t["name"] == "Invoice")
    c.link = next(lt["id"] for lt in onto["link_types"] if {lt["source_type_id"], lt["target_type_id"]} == {c.inv, c.type_id})
    return c


def _edit(w, **over):
    return {"op": "set_linked", "link_type_id": w.link, "property": "status", "value": "on hold",
            "only_if": {"property": "status", "op": "eq", "value": "open"}, **over}


def _save(w, status=200, linked=None, **over):
    body = {"name": "stop_credit", "title": "Stop credit", "object_type_id": w.type_id, "requires_approval": False,
            "edits": [{"op": "set_property", "property": "creditLimit", "value": 0}, linked or _edit(w)], **over}
    return w.call("PUT", "action-types", body, status)


def _run(w, key="C1", status=200, client=None, **over):
    return w.call("POST", "action-types/stop_credit/runs", {"object_id": w.ids[key], "parameters": {}, **over}, status, client)


def _statuses(w):
    return [w.props(k)["status"] for k in ("I1", "I2", "I3", "I4")]


def test_one_run_changes_the_linked_records_and_one_undo_puts_them_back(w):
    _save(w)
    plan = w.get(f"action-types/stop_credit/linked?object_id={w.ids['C1']}")["items"]
    assert [(p["property"], p["type"], {r["id"] for r in p["records"]}) for p in plan] == [
        ("status", "Invoice", {w.ids["I1"], w.ids["I3"]})]
    run = _run(w)
    assert _statuses(w) == ["on hold", "paid", "on hold", "open"] and w.props("C1")["creditLimit"] == 0
    # The invoice's own history shows the run that changed it, and not the ones that did not.
    assert [r["id"] for r in w.get(f"action-runs?object_id={w.ids['I1']}")["items"]] == [run["id"]]
    assert w.get(f"action-runs?object_id={w.ids['I2']}")["items"] == []
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert _statuses(w) == ["open", "paid", "open", "open"] and w.props("C1")["creditLimit"] == 5000


def test_undo_is_refused_whole_when_one_linked_record_changed_since(w):
    _save(w)
    run = _run(w)
    w.call("POST", f"objects/{w.ids['I3']}/properties", {"property": "status", "value": "disputed"})
    w.call("POST", f"action-runs/{run['id']}/undo", status=409)
    assert _statuses(w) == ["on hold", "paid", "disputed", "open"] and w.props("C1")["creditLimit"] == 0


def test_the_approver_sees_each_record_and_a_changed_list_must_be_asked_again(w):
    _save(w, requires_approval=True)
    _run(w)
    task = w.get("reviews")["items"][0]
    assert {o["id"] for o in task["objects"]} == {w.ids["C1"], w.ids["I1"], w.ids["I3"]}
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI9,C1,900,open\n")])
    assert "not the same ones" in w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]
    assert _statuses(w)[0] == "open"
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "reject"})
    _run(w)
    task = w.get("reviews")["items"][0]
    w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"})
    assert _statuses(w) == ["on hold", "paid", "on hold", "open"]


def test_an_agent_is_told_what_else_changes_and_still_waits(w):
    _save(w)
    call = _mcp(w)
    listed, _ = call("datagram_actions")
    assert listed["actions"][0]["also_changes"][0].startswith("status of each Invoice linked by")
    out, err = call("datagram_submit_action", action="stop_credit", object_id=w.ids["C1"], parameters={}, rationale="Unpaid for three months")
    assert not err and out["status"] == "waiting" and _statuses(w)[0] == "open"


def test_a_property_hidden_on_the_linked_type_closes_the_action_and_its_history(w):
    _save(w)
    editor = w.member("ed@example.com", "editor")
    run = _run(w)
    assert len(w.get("action-runs", editor)["items"]) == 1
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "status", "visible_to": "owner"})
    assert w.get("action-runs", editor)["items"] == []
    _run(w, "C2", 403, editor)
    w.call("POST", f"action-runs/{run['id']}/undo", status=403, client=editor)
    r = editor.get(f"/api/dg/workspaces/{w.ws}/action-types/stop_credit/linked?object_id={w.ids['C2']}", headers=H)
    assert r.status_code == 403


def test_webhooks_name_each_changed_record(w, monkeypatch):
    sent = []
    monkeypatch.setattr(W, "queue", lambda conn, ws, hook, event, data: sent.append(data))
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.webhooks.insert().values(id="wh_1", workspace_id=w.ws, name="x", url="https://example.com", ciphertext="",
                                                events=["action.applied"], active=True, created_at=T.now()))
    _save(w)
    _run(w)
    changes = sent[0]["changes"]
    assert "object" not in changes[0] and {c["object"]["key"] for c in changes[1:]} == {"i1", "i3"}


@pytest.mark.parametrize(("over", "says"), [
    ({"link_type_id": "lt_nope"}, "no such link"), ({"direction": "both"}, "direction"),
    ({"property": "nope"}, "not a property"), ({"property": "invoiceId"}, "identity key"),
    ({"only_if": {"property": "nope", "op": "is_set"}}, "not a property"),
    ({"special": "today"}, "exactly one"), ({"parameter": "reason", "value": None}, "unknown parameter")])
def test_bad_linked_edits_are_refused_on_saving(w, over, says):
    assert says in str(_save(w, 422, _edit(w, **over)))


def test_the_wrong_direction_is_refused(w):
    good = _save(w)["id"]
    d = next(a for a in w.get("action-types")["items"] if a["id"] == good)["edits"][1]
    assert d["object_type_id"] == w.inv
    assert "direction" in str(_save(w, 422, _edit(w, direction="in" if d["direction"] == "out" else "out")))


def test_an_action_on_an_interface_cannot_follow_a_link(w):
    w.call("PUT", "ontology/interfaces", {"name": "Party", "properties": [{"name": "city"}], "implementations": [
        {"object_type_id": w.type_id, "properties": {"city": "city"}}]})
    party = w.get("ontology")["interfaces"][0]["id"]
    assert "one type" in str(_save(w, 422, object_type_id=party, edits=[_edit(w)]))


def test_too_many_linked_records_are_refused_and_nothing_changes(w, monkeypatch):
    _save(w)
    monkeypatch.setattr(AX, "MAX_LINKED", 1)
    assert "2 linked records" in _run(w, status=409)["detail"]
    assert w.props("C1")["creditLimit"] == 5000


def test_nothing_linked_needs_it(w):
    _save(w, edits=[_edit(w)])
    _run(w)
    assert "no linked record" in _run(w, status=409)["detail"]


def test_a_removed_link_is_not_followed_and_usage_names_the_action(w):
    _save(w)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(sa.update(T.links).where(T.links.c.workspace_id == w.ws, sa.or_(
            T.links.c.source_id == w.ids["I1"], T.links.c.target_id == w.ids["I1"])).values(status="removed"))
    _run(w)
    assert _statuses(w) == ["open", "paid", "on hold", "open"]
    used = next(u for u in w.get(f"ontology/types/{w.inv}/usage")["used_by"] if u["name"] == "stop_credit")
    assert used["reads"] == [{"property": "status", "how": "changes it on linked records, a condition"}]
