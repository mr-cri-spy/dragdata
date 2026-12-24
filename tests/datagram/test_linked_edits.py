"""Actions that also change the records linked to their object: all together, seen first, undone together."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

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


def test_an_action_on_an_interface_cannot_follow_a_link_that_is_not_shared(w):
    w.call("PUT", "ontology/interfaces", {"name": "Party", "properties": [{"name": "city"}], "implementations": [
        {"object_type_id": w.type_id, "properties": {"city": "city"}}]})
    party = w.get("ontology")["interfaces"][0]["id"]
    assert "not a shared link" in str(_save(w, 422, object_type_id=party, edits=[_edit(w)]))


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


# --------------------------------------------------------------------------- hidden properties
def _hide(w, prop, to="owner"):
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": prop, "visible_to": to})


def test_an_action_that_uses_a_hidden_linked_property_is_not_listed(w):
    editor = w.member("ed@example.com", "editor")
    _save(w, linked=_edit(w, only_if={"property": "amount", "op": "gt", "value": 250}))
    assert len(w.get("action-types", editor)["items"]) == len(_mcp(w)("datagram_actions")[0]["actions"]) == 1
    _hide(w, "amount")
    assert w.get("action-types", editor)["items"] == [] and _mcp(w)("datagram_actions")[0]["actions"] == []
    assert len(w.get("action-types")["items"]) == 1


@pytest.mark.parametrize("approval", [False, True])
def test_a_run_stays_closed_by_what_it_read_after_the_action_changes(w, approval):
    editor = w.member("ed@example.com", "editor")
    _save(w, linked=_edit(w, only_if={"property": "amount", "op": "gt", "value": 250}), requires_approval=approval)
    asked = {"idempotency_key": "same-request-1"}
    run = _run(w, client=editor, **asked)
    if approval:
        w.call("POST", f"reviews/{w.get('reviews')['items'][0]['id']}/resolve", {"decision": "approve"})
    assert _statuses(w)[2] == "on hold"
    _save(w)  # the same action, which no longer reads the amount
    assert _run(w, client=editor, **asked)["repeated"]
    _hide(w, "amount")
    assert [r["id"] for r in w.get("action-runs")["items"]] == [run["id"]]
    assert w.get("action-runs", editor)["items"] == []
    w.call("POST", f"action-runs/{run['id']}/undo", status=403, client=editor)
    assert "hidden" in _run(w, status=403, client=editor, **asked)["detail"]
    assert _statuses(w)[2] == "on hold"


@pytest.mark.parametrize("approval", [False, True])
def test_a_later_condition_does_not_close_an_earlier_run(w, approval):
    editor = w.member("ed@example.com", "editor")
    _save(w, requires_approval=approval)
    run = _run(w, client=editor)
    _save(w, linked=_edit(w, only_if={"property": "amount", "op": "gt", "value": 250}))
    _hide(w, "amount")
    assert w.get("action-types", editor)["items"] == []
    assert [r["id"] for r in w.get("action-runs", editor)["items"]] == [run["id"]]


def test_an_agent_is_not_given_back_a_request_that_read_a_hidden_property(w):
    _save(w, linked=_edit(w, only_if={"property": "amount", "op": "gt", "value": 250}))
    ask = {"action": "stop_credit", "object_id": w.ids["C1"], "parameters": {}, "rationale": "Unpaid for three months"}
    first = _mcp(w)("datagram_submit_action", **ask)[0]
    assert not _mcp(w)("datagram_submit_action", **ask)[0]["created"]
    _save(w)
    _hide(w, "amount")
    second = _mcp(w)("datagram_submit_action", **ask)[0]
    assert second["created"] and second["run_id"] != first["run_id"]


# --------------------------------------------------------------------------- which records, and in what order
def test_the_same_edit_with_and_without_a_direction_is_refused(w):
    good = _save(w)["id"]
    way = next(a for a in w.get("action-types")["items"] if a["id"] == good)["edits"][1]["direction"]
    assert "once" in _save(w, 422, edits=[_edit(w), _edit(w, direction=way, value="closed")])["detail"]


def test_an_optional_input_left_blank_changes_no_linked_record_and_hits_no_limit(w, monkeypatch):
    _save(w, parameters=[{"name": "status", "required": False}], linked=_edit(w, value=None, parameter="status"))
    path = f"action-types/stop_credit/linked?object_id={w.ids['C1']}"
    assert [x["records"] for x in w.get(path)["items"]] == [[]]
    assert [len(x["records"]) for x in w.get(path + "&given=status")["items"]] == [2]
    monkeypatch.setattr(AX, "MAX_LINKED", 1)
    _run(w)
    assert _statuses(w)[0] == "open" and w.props("C1")["creditLimit"] == 0
    _run(w, status=409, parameters={"status": "on hold"})


def test_two_links_to_one_record_apply_in_order_and_undo_together(w):
    # Asha is both the customer and the payer of I1, and the later edit puts the first value back.
    w.call("POST", "links", {"source_id": w.ids["C1"], "target_id": w.ids["I1"], "name": "pays"})
    pays = next(lt["id"] for lt in w.get("ontology")["link_types"] if lt["name"] == "pays")
    _save(w, edits=[_edit(w), _edit(w, link_type_id=pays, value="open")])
    run = _run(w)
    assert _statuses(w) == ["open", "paid", "on hold", "open"]
    assert [e["value"] for e in run["effects"] if e["object_id"] == w.ids["I1"]] == ["on hold", "open"]
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert _statuses(w) == ["open", "paid", "open", "open"]


def test_a_run_is_refused_when_the_list_the_person_saw_has_changed(w):
    _save(w)
    shown = [[r["id"] for r in x["records"]] for x in w.get(f"action-types/stop_credit/linked?object_id={w.ids['C1']}")["items"]]
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI9,C1,900,open\n")])
    assert "not the ones you were shown" in _run(w, status=409, linked=shown)["detail"]
    assert _statuses(w)[0] == "open" and w.props("C1")["creditLimit"] == 5000
    shown = [[r["id"] for r in x["records"]] for x in w.get(f"action-types/stop_credit/linked?object_id={w.ids['C1']}")["items"]]
    _run(w, linked=shown)
    assert _statuses(w)[0] == "on hold"


# --------------------------------------------------------------------------- two at once (PostgreSQL only)
def _only_linked(w):
    edits = w.get("action-types")["items"][0]["edits"]
    return AX.ActionDefinition(name="hold", title="Hold", object_type_id=w.type_id,
                               edits=[e for e in edits if e["op"] == "set_linked"])


def _both(*jobs):
    with ThreadPoolExecutor(len(jobs)) as pool:
        return [f.result(30) for f in [pool.submit(j) for j in jobs]]


def test_two_runs_that_deadlock_end_with_one_refused(w):
    if w.dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    _save(w)
    d = _only_linked(w)
    ready = Barrier(2)

    def customer():
        with w.dg.rt.engine.begin() as conn:
            AX._object(conn, w.ws, w.ids["C1"])
            ready.wait(10)
            try:
                AX._linked(conn, w.ws, d, w.ids["C1"], ())
            except AX.LinkedError as exc:
                conn.execute(sa.select(1))  # the caller can still use its transaction
                return str(exc)

    def invoice():
        with w.dg.rt.engine.connect() as conn:
            AX._object(conn, w.ws, w.ids["I1"])
            ready.wait(10)
            try:
                AX._object(conn, w.ws, w.ids["C1"])
            except sa.exc.OperationalError:
                return "stopped"
    refused, stopped = _both(customer, invoice)
    assert (refused is None) != (stopped is None) and "Try again" in (refused or "Try again")


def test_a_link_cannot_be_removed_between_the_list_and_the_change(w):
    if w.dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    _save(w)
    d = _only_linked(w)
    with w.dg.rt.engine.begin() as one, w.dg.rt.engine.connect() as two:
        assert [len(x) for x in AX._linked(one, w.ws, d, w.ids["C1"], ())] == [2]
        two.execute(sa.text("SET lock_timeout = '300ms'"))
        with pytest.raises(sa.exc.OperationalError):
            two.execute(sa.update(T.links).where(T.links.c.workspace_id == w.ws).values(status="removed"))


@pytest.fixture
def far(w):
    """Shipments of the invoices: two links away from the customer."""
    w.dg.upload(w.ws, [("shipments.csv", b"shipment_id,invoice_id,carrier,state\nS1,I1,A,ready\nS2,I2,A,ready\n"
                                         b"S3,I2,B,sent\nS4,I4,A,ready\n")])
    w.ids |= {o["key"].upper(): o["id"] for o in w.get("objects?size=50")["items"]}
    onto = w.get("ontology")
    w.ship = next(t["id"] for t in onto["object_types"] if t["name"] == "Shipment")
    w.second = next(lt["id"] for lt in onto["link_types"] if {lt["source_type_id"], lt["target_type_id"]} == {w.ship, w.inv})
    return w


def _chain(w, **over):
    return {"op": "set_linked", "link_type_id": w.link, "then": {"link_type_id": w.second}, "property": "state", "value": "stopped",
            "only_if": {"property": "state", "op": "eq", "value": "ready"}, **over}


def _states(w):
    return [w.props(k)["state"] for k in ("S1", "S2", "S3", "S4")]


def test_a_second_link_changes_records_two_links_away_and_undo_puts_them_back(far):
    _save(far, linked=_chain(far))
    plan = far.get(f"action-types/stop_credit/linked?object_id={far.ids['C1']}")["items"]
    assert [(p["type"], {r["id"] for r in p["records"]}) for p in plan] == [("Shipment", {far.ids["S1"], far.ids["S2"]})]
    run = _run(far)
    assert _states(far) == ["stopped", "stopped", "sent", "ready"] and _statuses(far) == ["open", "paid", "open", "open"]
    far.call("POST", f"action-runs/{run['id']}/undo")
    assert _states(far) == ["ready", "ready", "sent", "ready"]


def test_both_ends_of_a_chain_can_change_in_one_run(far):
    _save(far, edits=[_edit(far), _chain(far), _chain(far, property="carrier", value="none")])
    _run(far)
    assert _statuses(far) == ["on hold", "paid", "on hold", "open"] and _states(far) == ["stopped", "stopped", "sent", "ready"]


def test_the_approval_is_refused_when_a_link_in_between_changed(far):
    _save(far, linked=_chain(far), requires_approval=True)
    _run(far)
    far.dg.upload(far.ws, [("s2.csv", b"shipment_id,invoice_id,carrier,state\nS9,I3,A,ready\n")])
    task = far.get("reviews")["items"][0]
    assert "not the same ones" in far.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]


def test_a_chain_never_comes_back_to_the_object_itself(far):
    body = _chain(far, then={"link_type_id": far.link}, property="creditLimit", value=1, only_if=None)
    _save(far, edits=[body])
    assert far.get(f"action-types/stop_credit/linked?object_id={far.ids['C1']}")["items"][0]["records"] == []


def test_a_merged_record_in_between_leads_on_through_the_one_that_is_left(far):
    _save(far, linked=_chain(far))
    far.call("POST", f"objects/{far.ids['I3']}/merge", {"other_id": far.ids["I1"]})
    plan = far.get(f"action-types/stop_credit/linked?object_id={far.ids['C1']}")["items"]
    assert {r["id"] for r in plan[0]["records"]} == {far.ids["S1"], far.ids["S2"]}


@pytest.mark.parametrize(("then", "says"), [
    ({"link_type_id": "lt_nope"}, "Invoice has no such link"), ({}, "link_type_id"),
    ({"link_type_id": "SECOND", "direction": "WRONG"}, "does not run in that direction from Invoice")])
def test_bad_second_links_are_refused_on_saving(far, then, says):
    good = next(e for e in _save(far, linked=_chain(far)) and far.get("action-types")["items"][0]["edits"] if e["op"] == "set_linked")
    wrong = "in" if good["then"]["direction"] == "out" else "out"
    then = {k: {"SECOND": far.second, "WRONG": wrong}.get(v, v) for k, v in then.items()}
    assert says in str(_save(far, 422, _chain(far, then=then)))


def test_the_same_chain_twice_is_refused(far):
    assert "once" in str(_save(far, 422, edits=[_chain(far), _chain(far, value="other")]))


def test_a_definition_without_a_second_link_is_stored_as_before(far):
    _save(far)
    edits = far.get("action-types")["items"][0]["edits"]
    assert all("then" not in e for e in edits)


def test_agents_usage_and_visibility_know_the_chain(far):
    _save(far, linked=_chain(far))
    listed, _ = _mcp(far)("datagram_actions")
    text = listed["actions"][0]["also_changes"][0]
    assert text.startswith("state of each Shipment linked by") and "to every Invoice that is linked by" in text
    used = far.get(f"ontology/types/{far.inv}/usage")
    assert "goes through its links to reach other records" in str(used)
    editor = far.member("ed@example.com", "editor")
    far.call("PUT", f"ontology/types/{far.ship}/visibility", {"property": "state", "visible_to": "owner"})
    _run(far, "C1", 403, editor)
