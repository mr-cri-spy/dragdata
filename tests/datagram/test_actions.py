"""Governed actions: proposals that apply, configurable action types, approval, undo and "as of"."""
from __future__ import annotations

import time

import pytest

from dragdata.datagram import actions as AX
from dragdata.datagram import db as T
from dragdata.datagram.mcp_server import DataGramMCP

from .conftest import H

CUSTOMERS = b"customer_id,name,city,credit_limit\nC1,Asha Traders,Pune,5000\nC2,Asha Trader,Pune,7000\nC3,Bharat Foods,Delhi,100\n"


class Client:
    """A workspace with three customers, plus short helpers for the API."""

    def __init__(self, dg):
        self.dg, self.c = dg, dg.client
        self.ws = dg.workspace()
        dg.upload(self.ws, [("customers.csv", CUSTOMERS)])
        items = self.get("objects?size=50")["items"]
        self.ids = {o["key"].upper(): o["id"] for o in items}
        self.type_id = next(o["type_id"] for o in items if o["key"] == "c1")

    def get(self, path, client=None):
        r = (client or self.c).get(f"/api/dg/workspaces/{self.ws}/{path}")
        assert r.status_code == 200, r.text
        return r.json()

    def call(self, method, path, body=None, status=200, client=None):
        r = (client or self.c).request(method, f"/api/dg/workspaces/{self.ws}/{path}", json=body or {}, headers=H)
        assert r.status_code == status, r.text
        return r.json()

    def obj(self, key):
        return self.get(f"objects/{self.ids[key]}")

    def props(self, key):
        return self.obj(key)["object"]["properties"]

    def member(self, email, role):
        client = self.dg.new_user(email)
        self.call("POST", "members", {"email": email, "role": role})
        return client

    def definition(self, **over):
        return {"name": "raise_limit", "title": "Raise the credit limit", "object_type_id": self.type_id,
                "parameters": [{"name": "limit", "label": "New limit", "type": "number"},
                               {"name": "reason", "type": "choice", "choices": ["growth", "season"]},
                               {"name": "parent", "type": "object", "required": False, "object_type_id": self.type_id}],
                "checks": [{"property": "city", "op": "eq", "value": "pune", "message": "Only Pune customers qualify"},
                           {"parameter": "limit", "op": "lte", "value": 10000, "message": "The limit cannot pass 10,000"}],
                "edits": [{"op": "set_property", "property": "creditLimit", "parameter": "limit"},
                          {"op": "set_property", "property": "limit_reason", "parameter": "reason"},
                          {"op": "set_property", "property": "reviewed_on", "special": "today"},
                          {"op": "add_link", "name": "guaranteed by", "parameter": "parent"}], **over}

    def submit(self, key="C1", status=200, client=None, **over):
        body = {"object_id": self.ids[key], "parameters": {"limit": 9000, "reason": "growth"}, **over}
        return self.call("POST", "action-types/raise_limit/runs", body, status, client)


@pytest.fixture
def w(dg):
    return Client(dg)


def _mcp(w):
    server = DataGramMCP(w.dg.rt.engine, w.ws, w.dg.settings, actor="agent-7")

    def call(tool, **args):
        out = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": tool, "arguments": args}})["result"]
        return out.get("structuredContent") or out["content"][0]["text"], out["isError"]
    return call


# ---------------------------------------------------------------- agent proposals
def test_approved_property_proposal_changes_the_graph_and_can_be_undone(w):
    task, err = _mcp(w)("datagram_propose_change", title="Fix the city", change="set_property", object_id=w.ids["C1"],
                        property="city", value="Mumbai", rationale="The signed form on page 2 says Mumbai.")
    assert not err and w.props("C1")["city"] == "Pune"
    out = w.call("POST", f"reviews/{task['review_task_id']}/resolve", {"decision": "approve"})
    assert out["applied"] is True
    assert w.props("C1")["city"] == "Mumbai" and w.obj("C1")["object"]["conflicts"] == []
    run = w.get(f"action-runs?object_id={w.ids['C1']}")["items"][0]
    assert (run["via"], run["submitted_by"], run["status"]) == ("agent", "agent-7", "applied")
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert w.props("C1")["city"] == "Pune"
    w.call("POST", f"action-runs/{run['id']}/undo", status=409)


def test_approved_link_and_merge_proposals_apply_and_undo(w):
    call = _mcp(w)
    link, _ = call("datagram_propose_change", title="Same group", change="add_link", object_id=w.ids["C1"],
                   related_object_id=w.ids["C3"], link_name="part of group", rationale="Both name the same owner.")
    run = w.call("POST", f"reviews/{link['review_task_id']}/resolve", {"decision": "approve"})["run_id"]
    assert [lk["link_type"] for lk in w.obj("C1")["links"]] == ["part of group"]
    w.call("POST", f"action-runs/{run}/undo")
    assert w.obj("C1")["links"] == []
    w.call("POST", "links", {"source_id": w.ids["C1"], "target_id": w.ids["C3"], "name": "part of group"})
    assert len(w.obj("C1")["links"]) == 1  # a removed link can be made again

    merge, _ = call("datagram_propose_change", title="Same customer", change="merge_objects", object_id=w.ids["C1"],
                    related_object_id=w.ids["C2"], rationale="Same name and the same city.")
    run = w.call("POST", f"reviews/{merge['review_task_id']}/resolve", {"decision": "approve"})["run_id"]
    assert w.obj("C2")["object"]["status"] == "merged"
    w.call("POST", f"action-runs/{run}/undo")
    assert w.obj("C2")["object"]["status"] == "active"


def test_rejected_and_advice_only_proposals_change_nothing(w):
    call = _mcp(w)
    a, _ = call("datagram_propose_change", title="Fix it", change="set_property", object_id=w.ids["C1"], property="city",
                value="Goa", rationale="A guess from the file name.")
    w.call("POST", f"reviews/{a['review_task_id']}/resolve", {"decision": "reject"})
    assert w.props("C1")["city"] == "Pune"
    b, _ = call("datagram_propose_change", title="Rename the type", change="ontology", rationale="Client is clearer here.")
    out = w.call("POST", f"reviews/{b['review_task_id']}/resolve", {"decision": "approve"})
    assert out["applied"] is False and "yourself" in out["reason"]


def test_proposals_that_could_never_apply_are_refused_at_once(w):
    call = _mcp(w)
    base = {"title": "Bad one", "rationale": "Checking that this is refused."}
    for args, words in (({"change": "set_property", "object_id": w.ids["C1"], "property": "city"}, "needs value"),
                        ({"change": "set_property", "object_id": w.ids["C1"], "property": "nope", "value": 1}, "not a property"),
                        ({"change": "set_property", "object_id": w.ids["C1"], "property": "customerId", "value": "X"}, "identity key"),
                        ({"change": "merge_objects", "object_id": w.ids["C1"], "related_object_id": w.ids["C1"]}, "different")):
        data, err = call("datagram_propose_change", **base, **args)
        assert err and words in str(data), args


def test_a_second_manual_edit_replaces_the_first_and_undo_goes_in_order(w):
    path = f"objects/{w.ids['C1']}/properties"
    first = w.call("POST", path, {"property": "city", "value": "Goa"})["run_id"]
    second = w.call("POST", path, {"property": "city", "value": "Surat"})["run_id"]
    assert w.props("C1")["city"] == "Surat" and w.obj("C1")["object"]["conflicts"] == []
    w.call("POST", f"action-runs/{first}/undo", status=409)
    assert w.get("action-runs")["items"][1]["status"] == "applied"  # the refused undo left no trace
    w.call("POST", f"action-runs/{second}/undo")
    assert w.props("C1")["city"] == "Goa"
    w.call("POST", f"action-runs/{first}/undo")
    assert w.props("C1")["city"] == "Pune"


# ---------------------------------------------------------------- configurable actions
def test_action_runs_its_edits_after_someone_else_approves(w):
    w.call("PUT", "action-types", w.definition())
    editor = w.member("editor@example.com", "editor")
    run = w.submit(client=editor, parameters={"limit": "9,000", "reason": "growth", "parent": w.ids["C3"]})
    assert run["status"] == "waiting" and "limit_reason" not in w.props("C1")
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, 403, editor)
    assert w.get("reviews")["items"][0]["status"] == "open"  # a refused approval leaves it waiting
    assert w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})["applied"]
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"}, 409)
    p = w.props("C1")
    assert (p["creditLimit"], p["limit_reason"], len(p["reviewed_on"])) == (9000, "growth", 10)
    assert [lk["link_type"] for lk in w.obj("C1")["links"]] == ["guaranteed by"]
    w.call("POST", f"action-runs/{run['id']}/undo")
    p = w.props("C1")
    assert p["creditLimit"] == 5000 and "limit_reason" not in p and w.obj("C1")["links"] == []


def test_checks_inputs_and_roles_are_enforced(w):
    w.call("PUT", "action-types", w.definition(requires_approval=False))
    viewer, editor = w.member("v@example.com", "viewer"), w.member("e@example.com", "editor")
    assert "Only Pune" in w.submit("C3", 409)["detail"]
    assert "10,000" in w.submit(status=409, parameters={"limit": 10001, "reason": "growth"})["detail"]
    for bad, words in (({"limit": "lots", "reason": "growth"}, "must be a number"), ({"reason": "growth"}, "required"),
                       ({"limit": 1, "reason": "luck"}, "one of"), ({"limit": 1, "reason": "growth", "x": 1}, "Unknown"),
                       ({"limit": True, "reason": "growth"}, "must be a number"),
                       ({"limit": 1, "reason": "growth", "parent": "obj_none"}, "not found")):
        assert words in str(w.submit(status=404 if words == "not found" else 422, parameters=bad)["detail"])
    w.submit(status=403, client=viewer)
    w.call("PUT", "action-types", w.definition(), 403, editor)
    assert w.props("C1").get("limit_reason") is None and w.get("action-runs")["items"] == []
    assert w.submit(client=editor)["status"] == "applied" and w.props("C1")["limit_reason"] == "growth"


def test_owner_only_action_and_idempotency(w):
    w.call("PUT", "action-types", w.definition(requires_approval=False, required_role="owner"))
    editor = w.member("e@example.com", "editor")
    w.submit(status=403, client=editor)
    first = w.submit(idempotency_key="request-0001")
    again = w.submit(idempotency_key="request-0001")
    assert again["id"] == first["id"] and again["repeated"] and len(w.get("action-runs")["items"]) == 1
    w.submit("C2", 409, idempotency_key="request-0001")
    w.call("POST", f"action-runs/{first['id']}/undo", status=403, client=editor)


def test_checks_run_again_at_approval_and_a_changed_action_must_be_resubmitted(w):
    w.call("PUT", "action-types", w.definition())
    run = w.submit()
    w.call("POST", f"objects/{w.ids['C1']}/properties", {"property": "city", "value": "Delhi"})
    path = f"reviews/{run['review_task_id']}/resolve"
    assert "Only Pune" in w.call("POST", path, {"decision": "approve"}, 409)["detail"]
    w.call("PUT", "action-types", w.definition(checks=[]))
    assert "changed" in w.call("POST", path, {"decision": "approve"}, 409)["detail"]
    w.call("POST", path, {"decision": "reject"})
    assert next(r for r in w.get("action-runs")["items"] if r["id"] == run["id"])["status"] == "rejected"


@pytest.mark.parametrize("over", [
    {"edits": []}, {"edits": [{"op": "set_property", "property": "city", "parameter": "ghost"}]},
    {"edits": [{"op": "set_property", "property": "city"}]}, {"edits": [{"op": "run_sql", "sql": "drop"}]},
    {"edits": [{"op": "add_link", "name": "x", "parameter": "limit"}]}, {"name": "Bad Name"},
    {"checks": [{"property": "city", "op": "in", "value": "Pune", "message": "bad"}]},
    {"edits": [{"op": "set_property", "property": "customerId", "value": "X"}]},
    {"edits": [{"op": "set_property", "property": "new; prop", "value": "X"}]},
    {"checks": [{"property": "ghost", "op": "is_set", "message": "bad"}]}])
def test_bad_definitions_are_refused(w, over):
    w.call("PUT", "action-types", w.definition(**over), 422)


def test_another_workspace_cannot_use_or_see_the_action(w):
    w.call("PUT", "action-types", w.definition(requires_approval=False))
    run = w.submit()
    other = w.dg.workspace("Other")
    base = f"/api/dg/workspaces/{other}"
    assert w.c.get(f"{base}/action-types").json()["items"] == [] and w.c.get(f"{base}/action-runs").json()["items"] == []
    body = {"object_id": w.ids["C1"], "parameters": {"limit": 1, "reason": "growth"}}
    assert w.c.post(f"{base}/action-types/raise_limit/runs", json=body, headers=H).status_code == 404
    assert w.c.post(f"{base}/action-runs/{run['id']}/undo", headers=H).status_code == 404
    assert w.c.put(f"{base}/action-types", json=w.definition(), headers=H).status_code == 404


def test_retired_action_cannot_run_but_its_history_can_be_undone(w):
    aid = w.call("PUT", "action-types", w.definition(requires_approval=False))["id"]
    run = w.submit()
    w.call("DELETE", f"action-types/{aid}")
    w.submit(status=404)
    w.call("POST", f"action-runs/{run['id']}/undo")
    assert w.props("C1")["creditLimit"] == 5000


def test_agent_can_submit_an_action_but_never_apply_it(w):
    w.call("PUT", "action-types", w.definition(requires_approval=False))
    call = _mcp(w)
    listed, _ = call("datagram_actions")
    assert listed["actions"][0]["input_schema"]["required"] == ["limit", "reason"]
    args = {"action": "raise_limit", "object_id": w.ids["C1"], "rationale": "Orders doubled since June.",
            "parameters": {"limit": 8000, "reason": "growth"}}
    run, err = call("datagram_submit_action", **args)
    assert not err and run["status"] == "waiting" and w.props("C1")["creditLimit"] == 5000
    again, _ = call("datagram_submit_action", **args)
    assert again["run_id"] == run["run_id"] and not again["created"]
    data, err = call("datagram_submit_action", **{**args, "object_id": w.ids["C3"]})
    assert err and "Only Pune" in str(data)
    w.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})
    assert w.props("C1")["creditLimit"] == 8000


@pytest.mark.parametrize("left,op,right,want", [
    ("10", "gt", 9, True), ("1,000", "eq", 1000, True), ("abc", "gt", 5, False), (None, "ne", "x", True),
    (None, "lt", 5, False), ("2026-01-02", "gt", "2026-01-01", True), ("Open", "in", ["open", "held"], True),
    ("x", "not_in", ["y"], True), ("", "is_empty", None, True), (0, "is_set", None, True), ("NaN", "gt", 1, False)])
def test_compare(left, op, right, want):
    assert AX.compare(left, op, right) is want


# ---------------------------------------------------------------- as of
def _graph(w, at=None):
    g = w.c.get(f"/api/dg/workspaces/{w.ws}/graph", params={"as_of": at} if at else {}).json()
    return {n["id"]: n["title"] for n in g["nodes"]}, {(e["source"], e["target"]) for e in g["edges"]}


def _moment():
    time.sleep(0.02)
    at = T.now().isoformat()
    time.sleep(0.02)
    return at


def test_as_of_shows_titles_links_and_merges_from_that_time(w):
    c1, c2, c3 = w.ids["C1"], w.ids["C2"], w.ids["C3"]
    w.call("POST", "links", {"source_id": c2, "target_id": c3, "name": "supplies"})
    start = _moment()
    w.call("POST", f"objects/{c1}/properties", {"property": "name", "value": "Asha Group"})
    renamed = _moment()
    merge = w.call("POST", f"objects/{c1}/merge", {"other_id": c2})["merge_id"]
    merged = _moment()
    w.call("POST", f"merges/{merge}/undo")
    undone = _moment()
    link = w.call("POST", "links", {"source_id": c1, "target_id": c3, "name": "owns"})["run_id"]
    linked = _moment()
    w.call("POST", f"action-runs/{link}/undo")

    titles, edges = _graph(w, start)
    assert titles[c1] == "Asha Traders" and c2 in titles and edges == {(c2, c3)}
    assert _graph(w, renamed)[0][c1] == "Asha Group"
    titles, edges = _graph(w, merged)
    assert c2 not in titles and edges == {(c1, c3)}
    titles, edges = _graph(w, undone)
    assert c2 in titles and edges == {(c2, c3)}
    assert _graph(w, linked)[1] == {(c2, c3), (c1, c3)}
    assert _graph(w)[1] == {(c2, c3)}
