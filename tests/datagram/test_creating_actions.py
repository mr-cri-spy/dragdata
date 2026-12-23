"""Actions that create a record: linked to its object, traceable, approved like any other, and undone safely."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import webhooks as W

from .test_actions import Client, _mcp

INVOICES = b"invoice_id,customer_id,amount,status\nI1,C1,100,open\nI2,C2,200,paid\n"


@pytest.fixture
def w(dg):
    c = Client(dg)
    dg.upload(c.ws, [("invoices.csv", INVOICES)])
    c.ids |= {o["key"].upper(): o["id"] for o in c.get("objects?size=50")["items"]}
    onto = c.get("ontology")
    c.inv = next(t["id"] for t in onto["object_types"] if t["name"] == "Invoice")
    c.link = next(lt["id"] for lt in onto["link_types"] if {lt["source_type_id"], lt["target_type_id"]} == {c.inv, c.type_id})
    return c


FOLLOW_UP = {"op": "create_object", "new_type": "Follow up", "link_name": "about", "values": [
    {"property": "subject", "parameter": "subject"}, {"property": "dueOn", "parameter": "due"},
    {"property": "status", "value": "open"}, {"property": "askedBy", "special": "submitted_by"}]}


def _follow_up(w, status=200, edit=None, **over):
    return w.call("PUT", "action-types", {
        "name": "follow_up", "title": "Log a follow-up", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "subject"}, {"name": "due", "type": "date", "required": False}],
        "edits": [{**FOLLOW_UP, **(edit or {})}], **over}, status)


def _invoice(w, **over):
    """An action that adds an invoice under the number the person types."""
    return w.call("PUT", "action-types", {
        "name": "bill", "title": "Add an invoice", "object_type_id": w.type_id, "requires_approval": False,
        "parameters": [{"name": "number"}, {"name": "amount", "type": "number"}],
        "edits": [{"op": "create_object", "object_type_id": w.inv, "link_type_id": w.link, "key": "number",
                   "values": [{"property": "amount", "parameter": "amount"}, {"property": "status", "value": "open"}]}], **over})


def _run(w, name="follow_up", key="C1", status=200, client=None, **parameters):
    return w.call("POST", f"action-types/{name}/runs", {"object_id": w.ids[key], "parameters": parameters}, status, client)


def _bill(w, number="I9", status=200, client=None, amount=900):
    return _run(w, "bill", status=status, client=client, number=number, amount=amount)


def _made(run):
    return next(e["object_id"] for e in run["effects"] if e["op"] == "create_object")


def _all(w, kind):
    return [o for o in w.get("objects?size=100")["items"] if o["type"] == kind]


def test_a_new_kind_of_record_is_created_linked_and_traceable(w):
    _follow_up(w)
    run = _run(w, subject="Call about I1", due="2027-01-10")
    seen = w.get(f"objects/{_made(run)}")
    o = seen["object"]
    assert (o["type"], o["title"]) == ("FollowUp", "Call about I1")
    assert {k: v for k, v in o["properties"].items() if k != "followUpId"} == {
        "subject": "Call about I1", "dueOn": "2027-01-10", "status": "open", "askedBy": "admin@example.com"}
    assert o["properties"]["followUpId"].startswith("FU-")
    near = w.get(f"graph/neighbors/{w.ids['C1']}")
    assert _made(run) in {n["id"] for n in near["nodes"]}
    lineage = str(w.get(f"objects/{_made(run)}/lineage"))
    assert "manual_edit" in lineage and "admin@example.com" in lineage
    # The run is in the history of both objects.
    assert [r["id"] for r in w.get(f"action-runs?object_id={_made(run)}")["items"]] == [run["id"]]
    again = _run(w, subject="Call about I1")
    assert _made(again) != _made(run) and "dueOn" not in w.get(f"objects/{_made(again)}")["object"]["properties"]


def test_undo_hides_it_and_the_same_number_can_be_used_again(w):
    _invoice(w)
    run = _bill(w)
    assert len(_all(w, "Invoice")) == 3
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert len(_all(w, "Invoice")) == 2
    assert _made(run) not in {n["id"] for n in w.get(f"graph/neighbors/{w.ids['C1']}")["nodes"]}
    second = _bill(w, " i9 ", amount=950)
    assert _made(second) == _made(run) and w.get(f"objects/{_made(run)}")["object"]["properties"]["amount"] == 950
    assert _made(run) in {n["id"] for n in w.get(f"graph/neighbors/{w.ids['C1']}")["nodes"]}


@pytest.mark.parametrize("later", ["edit", "file", "link", "merge"])
def test_undo_is_refused_once_something_else_uses_the_record(w, later):
    _invoice(w)
    run = _bill(w)
    oid = _made(run)
    if later == "edit":
        w.call("POST", f"objects/{oid}/properties", {"property": "status", "value": "paid"})
    elif later == "file":
        w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI9,C1,900,open\n")])
    elif later == "link":
        w.call("POST", "links", {"source_id": oid, "target_id": w.ids["C3"], "name": "guaranteed by"})
    else:
        w.call("POST", f"objects/{w.ids['I1']}/merge", {"other_id": oid})
    assert "which this created" in w.call("POST", f"action-runs/{run['id']}/undo", status=409)["detail"]


def test_a_file_loaded_later_adds_to_the_record_and_deleting_it_leaves_the_record(w):
    _invoice(w)
    oid = _made(_bill(w))
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI9,C1,900,paid\n")])
    seen = w.get(f"objects/{oid}")["object"]
    assert [c["property"] for c in seen["conflicts"]] == ["status"] and len(_all(w, "Invoice")) == 3
    f = next(f["id"] for f in w.get("files")["items"] if f["filename"] == "more.csv")
    w.call("DELETE", f"files/{f}")
    assert w.get(f"objects/{oid}")["object"]["properties"]["status"] == "open"


def test_a_number_that_is_taken_is_refused_when_asked_and_when_approved(w):
    _invoice(w)
    assert "Invoice i1 already exists" in _bill(w, "I1", 409)["detail"]
    _invoice(w, requires_approval=True)
    assert _bill(w, "I7")["status"] == "waiting" and len(_all(w, "Invoice")) == 2
    w.dg.upload(w.ws, [("more.csv", b"invoice_id,customer_id,amount,status\nI7,C1,700,open\n")])
    task = next(t for t in w.get("reviews")["items"] if t["kind"] == "action_run")
    assert "already" in w.call("POST", f"reviews/{task['id']}/resolve", {"decision": "approve"}, 409)["detail"]


def test_an_agent_is_told_what_is_created_and_a_person_approves(w):
    _follow_up(w)
    call = _mcp(w)
    listed, _ = call("datagram_actions")
    assert listed["actions"][0]["creates"] == ["one FollowUp linked by about, with subject, dueOn, status, askedBy"]
    out, err = call("datagram_submit_action", action="follow_up", object_id=w.ids["C1"], parameters={"subject": "Chase"},
                    rationale="Unpaid for a month")
    assert not err and out["status"] == "waiting" and _all(w, "FollowUp") == []
    assert w.get("reviews")["items"][0]["payload"]["creates"] == ["FollowUp"]
    w.call("POST", f"reviews/{out['review_task_id']}/resolve", {"decision": "approve"})
    made = w.get(f"objects/{_all(w, 'FollowUp')[0]['id']}")["object"]
    assert made["properties"]["askedBy"] == "agent-7"


def test_a_property_hidden_on_the_created_type_closes_the_action_and_its_history(w):
    _invoice(w)
    editor = w.member("ed@example.com", "editor")
    run = _bill(w, client=editor)
    assert len(w.get("action-runs", editor)["items"]) == 1
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "amount", "visible_to": "owner"})
    assert w.get("action-runs", editor)["items"] == [] and w.get("action-types", editor)["items"] == []
    _bill(w, "I8", 403, editor)
    w.call("POST", f"action-runs/{run['id']}/undo", status=403, client=editor)


def test_webhooks_name_the_record_without_what_viewers_cannot_see(w, monkeypatch):
    sent = []
    monkeypatch.setattr(W, "queue", lambda conn, ws, hook, event, data: sent.append(data))
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.webhooks.insert().values(id="wh_1", workspace_id=w.ws, name="x", url="https://example.com", ciphertext="",
                                                events=["action.applied"], active=True, created_at=T.now()))
    _invoice(w)
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "amount", "visible_to": "owner"})
    _bill(w)
    change = sent[0]["changes"][0]
    assert (change["op"], change["object"]["type"], change["object"]["key"]) == ("create_object", "Invoice", "i9")
    assert {"property": "amount", "hidden": True} in change["values"] and "900" not in str(change)


def test_a_rename_reaches_what_the_action_fills_in(w):
    _invoice(w, requires_approval=True)
    waiting = _bill(w)
    w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "amount", "to": "total"})
    uses = w.get(f"ontology/types/{w.inv}/usage")["used_by"]
    assert any(r["property"] == "total" for u in uses if u["name"] == "bill" for r in u["reads"])
    w.call("POST", f"reviews/{waiting['review_task_id']}/resolve", {"decision": "approve"})
    made = next(o for o in _all(w, "Invoice") if o["key"] == "i9")
    assert w.get(f"objects/{made['id']}")["object"]["properties"]["total"] == 900


def test_saving_again_uses_the_same_type_and_link(w):
    _follow_up(w)
    before = w.get("ontology")
    _follow_up(w)
    after = w.get("ontology")
    assert len(before["object_types"]) == len(after["object_types"]) and len(before["link_types"]) == len(after["link_types"])


@pytest.mark.parametrize(("edit", "says"), [
    ({"object_type_id": "ot_x"}, "exactly one"), ({"new_type": None}, "exactly one"),
    ({"new_type": None, "object_type_id": "ot_x"}, "not found"), ({"link_type_id": "lt_x"}, "not both"),
    ({"link_type_id": "lt_x", "link_name": None}, "No such link"), ({"key": "nope"}, "text or number"),
    ({"key": "due"}, "text or number"), ({"new_type": "<b>"}, "pattern"),
    ({"values": [{"property": "a b", "value": 1}]}, "cannot be a new property"),
    ({"values": [{"property": "followUpId", "value": 1}]}, "gives each new record"),
    ({"values": [{"property": "x", "value": 1}, {"property": "x", "value": 2}]}, "once"),
    ({"values": [{"property": "x", "parameter": "nope"}]}, "unknown parameter")])
def test_bad_definitions_are_refused_and_leave_no_type_behind(w, edit, says):
    assert says in str(_follow_up(w, 404 if says == "not found" else 422, edit))
    assert "FollowUp" not in {t["name"] for t in w.get("ontology")["object_types"]}


def test_types_that_datagram_fills_in_itself_are_refused(w):
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.object_types.update().where(T.object_types.c.id == w.inv).values(origin="cashflow_domain_pack"))
    r = w.c.put(f"/api/dg/workspaces/{w.ws}/action-types", headers={"x-datagram-client": "web"}, json={
        "name": "bill", "title": "Add an invoice", "object_type_id": w.type_id,
        "edits": [{"op": "create_object", "object_type_id": w.inv, "values": []}]})
    assert r.status_code == 422 and "fills in Invoice itself" in r.text


def test_two_people_cannot_create_the_same_record_at_once(w):
    if w.dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("needs PostgreSQL")
    _invoice(w)
    path = f"/api/dg/workspaces/{w.ws}/action-types/bill/runs"
    body = {"object_id": w.ids["C1"], "parameters": {"number": "I9", "amount": 5}}
    with ThreadPoolExecutor(4) as pool:
        got = sorted(r.status_code for r in pool.map(
            lambda _: w.c.post(path, json=body, headers={"x-datagram-client": "web"}), range(4)))
    assert got == [200, 409, 409, 409]
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.objects).where(T.objects.c.key_value == "i9")).scalar() == 1
