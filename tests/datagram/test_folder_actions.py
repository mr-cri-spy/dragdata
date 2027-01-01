"""Actions in folders: the team of a folder asks, an owner decides, and a label on the folder hides them."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram.mcp_server import DataGramMCP

from . import test_folder_teams as teams
from .conftest import H
from .test_folders import _folder

s, t = teams.s, teams.t


@pytest.fixture
def a(t):
    t.kind = {x["name"]: x["id"] for x in t.get("ontology")["object_types"]}

    def action(name, folder=None, client=None, status=200, **more):
        return t.call("PUT", "action-types" + (f"?folder_id={folder}" if folder else ""), {
            "name": name, "title": name, "object_type_id": t.kind["Customer"], "parameters": [{"name": "note", "type": "text"}],
            "edits": [{"op": "set_property", "property": "zone", "parameter": "note"}], "required_role": "editor", "requires_approval": False, **more}, status, client)
    t.action = action
    t.actions = lambda client=None: {x["name"]: x for x in t.get("action-types", client)["items"] if x["name"] != "raise_limit"}
    t.places = lambda client=None: {n: (x["folder_id"], x["may_change"], x["may_ask"]) for n, x in t.actions(client).items()}
    t.move = lambda name, to, status=200, client=None: t.call(
        "POST", "folders/actions", {"action_type_id": t.actions()[name]["id"], "folder_id": to}, status, client)
    t.decide = lambda asked, decision="approve", status=200, client=None: t.call(
        "POST", f"reviews/{asked['review_id']}/resolve", {"decision": decision}, status, client)
    t.run = lambda name, client=None, status=200, key="C1": t.call(
        "POST", f"action-types/{name}/runs", {"object_id": t.ids[key], "parameters": {"note": "north"}}, status, client)
    return t


def test_the_team_of_a_folder_asks_and_an_owner_decides(a):
    top, away = _folder(a, "Sales"), _folder(a, "Finance")
    v = a.viewer
    a.action("mine", top, v, 403)
    a.action("mine", top, a.editor, 403)
    a.team(top, "viewer")
    asked = a.action("mine", top, v)  # also where the workspace does not review its changes
    assert asked["proposed"] and a.actions() == {}
    a.action("mine", None, v, 403)
    a.action("mine", away, v, 403)
    a.action("mine", top, a.editor, 403)
    a.decide(asked, status=403, client=a.editor)
    a.decide(asked)
    assert a.places() == {"mine": (top, True, False)} and a.places(v) == {"mine": (top, False, True)}
    assert a.places(a.editor) == {"mine": (top, False, False)}
    better = a.action("mine", None, v, title="Better")  # one that is there stays where it is
    assert a.actions()["mine"]["title"] == "mine"
    a.decide(better)
    assert (a.actions()["mine"]["title"], a.actions()["mine"]["folder_id"]) == ("Better", top)
    a.action("ours")
    a.action("ours", top, v, 403, title="Taken over")  # it lies in no folder, whatever the request says
    a.call("DELETE", f"action-types/{a.actions()['ours']['id']}", status=403, client=v)
    gone = a.call("DELETE", f"action-types/{a.actions()['mine']['id']}", client=v)
    assert "mine" in a.actions()
    a.decide(gone)
    assert "mine" not in a.actions()
    a.action("mine")
    assert a.actions()["mine"]["folder_id"] == top  # one that comes back is where it was


def test_what_was_asked_for_falls_with_the_team_and_with_a_change(a):
    top = _folder(a, "Sales")
    a.action("mine", top)
    a.team(top, "viewer")
    asked = a.action("mine", None, a.viewer, title="Better")
    a.team(top)
    a.decide(asked, status=409)
    a.team(top, "viewer", "editor")
    a.action("mine", title="Other")
    assert "changed since" in a.decide(asked, status=409)["detail"]
    a.decide(asked, "reject")
    asked = a.action("fresh", top, a.editor)
    a.team(top)
    assert a.decide(asked, status=403)["detail"]
    assert "fresh" not in a.actions()


def test_others_only_learn_that_somebody_asked(a):
    top = _folder(a, "Sales")
    a.team(top, "viewer")
    asked = a.action("zebra_plan", top, a.viewer)
    text = lambda client: a.get("reviews?status=open", client)  # noqa: E731
    assert "zebra_plan" in str(text(a.c)) and "zebra_plan" in str(text(a.viewer))
    seen = text(a.editor)
    assert "A change to an action" in str(seen) and "zebra" not in str(seen)
    a.call("GET", f"reviews/{asked['review_id']}/effect", status=403, client=a.editor)
    a.get(f"reviews/{asked['review_id']}/effect")


def test_only_owners_move_an_action_out_of_reach(a):
    top, own = _folder(a, "Sales"), _folder(a, "Own")
    a.action("mine")
    a.move("mine", top, 403, a.viewer)
    a.move("mine", top)
    a.team(top, "viewer")
    a.move("mine", own, 403, a.viewer)
    a.move("mine", None, 403, a.viewer)
    a.move("mine", "fdr_none", 404)
    a.call("POST", "folders/actions", {"action_type_id": "at_none", "folder_id": top}, 404)
    a.move("mine", None)
    assert a.actions()["mine"]["folder_id"] is None
    assert {x["action"] for x in a.get("audit")["items"]} >= {"action_type.moved", "action_type.saved"}


def test_an_editor_does_not_gain_a_say_in_an_action_by_moving_it(a):
    """Who is in the team of a folder may ask about the actions in it, so an editor there must not fetch one from elsewhere."""
    top = _folder(a, "Sales")
    a.action("mine")
    a.team(top, "editor")
    a.action("mine", None, a.editor, 403, title="Mine now")
    assert "Only an owner can move" in a.move("mine", top, 403, a.editor)["detail"]


def test_a_label_on_the_folder_hides_its_actions(a):
    top = _folder(a, "Board")
    low = _folder(a, "Plans", top)
    a.action("zebra_plan", low, title="Take over Zebra Ltd")
    a.action("zebra_wait", low, requires_approval=True)
    a.action("zebra_gone", low)
    a.action("open", title="Open")
    a.run("zebra_plan")
    a.run("zebra_gone", key="C3")
    waiting = a.run("zebra_wait", key="C2")
    a.call("PUT", "measures", {"kind": "rule", "name": "limits", "title": "Limits", "object_type_id": a.kind["Customer"],
                               "conditions": [{"property": "city", "op": "is_set"}], "aggregate": "count"})
    a.call("POST", "automations", {"rule": "limits", "action": "zebra_wait", "parameters": {"note": "x"}})
    a.call("DELETE", f"action-types/{a.actions()['zebra_gone']['id']}")

    def tells(client):
        seen = a.everything(client)
        return sorted(u.split(f"{a.ws}/")[-1] for u, (_, text) in seen.items() if "zebra" in text.lower())
    assert {"action-types", "flow"} <= set(tells(a.viewer))
    lid = a.label((), folders=[top], people=[a.person("editor@example.com")])["id"]
    assert tells(a.viewer) == [] and {"action-types", "flow", "audit"} <= set(tells(a.c)) and "action-types" in tells(a.editor)
    a.run("zebra_plan", a.viewer, 403)
    runs = a.get("action-runs")["items"]
    assert not any("zebra" in str(r) for r in a.get("action-runs", a.viewer)["items"])
    a.call("POST", f"action-runs/{runs[0]['id']}/undo", status=403, client=a.viewer)
    agent = DataGramMCP(a.dg.rt.engine, a.ws, a.dg.settings, actor="agent-7")
    for tool, given in (("datagram_actions", {}), ("datagram_submit_action", {"action": "zebra_plan", "object_id": a.ids["C1"], "rationale": "because of this row", "parameters": {"note": "x"}})):
        out = str(agent.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": given}}))
        assert "Zebra Ltd" not in out and ("open" in out or "no action" in out)
    me = a.person("viewer@example.com")
    a.label((), lid=lid, folders=[top], people=[me])
    e = a.editor
    assert tells(e) == []
    a.run("zebra_plan", e, 404)
    task = next(x["id"] for x in a.get("reviews")["items"] if x["kind"] == "action_run" and x["payload"].get("run_id") == waiting["id"])
    a.call("POST", f"reviews/{task}/resolve", {"decision": "approve"}, 403, e)
    a.move("zebra_plan", None, 404, e)
    a.team(top, "editor")
    a.action("zebra_plan", low, e, 409)
    a.call("DELETE", f"action-types/{a.actions()['zebra_plan']['id']}", status=404, client=e)


def test_a_label_can_keep_an_owner_out_too(a):
    top = _folder(a, "Board")
    a.action("zebra_plan", top, title="Zebra")
    a.call("PUT", "measures", {"kind": "rule", "name": "limits", "title": "Limits", "object_type_id": a.kind["Customer"],
                               "conditions": [{"property": "city", "op": "is_set"}], "aggregate": "count"})
    rule = {"rule": "limits", "action": "zebra_plan", "parameters": {"note": "x"}}
    a.call("POST", "automations", rule)
    second = a.member("second@example.com", "owner")
    a.label((), folders=[top], people=[a.me], keepers=[a.me])
    assert "zebra" not in str(a.get("action-types", second)).lower() and "zebra" in str(a.get("action-types")).lower()
    seen = str(a.get("automations", second))
    assert "security label keeps" in seen and "zebra" not in seen.lower()
    a.action("zebra_plan", None, second, 409)
    a.call("POST", "automations", rule, 404, second)
    a.call("POST", "automations/preview", rule, 404, second)
    assert "zebra" not in str(a.get("audit", second)).lower()


def test_a_dashboard_does_not_offer_a_hidden_action_and_nobody_drops_it_unseen(a):
    top = _folder(a, "Board")
    a.action("zebra", top)
    tile = {"kind": "list", "object_type_id": a.kind["Customer"], "columns": ["name"], "action": "zebra", "title": "Who"}
    did = a.call("POST", "dashboards", {"name": "Shown", "tiles": [tile], "version": None})["id"]
    lid = a.label((), folders=[top])["id"]
    assert "zebra" not in str(a.get(f"dashboards/{did}", a.editor)) and a.get(f"dashboards/{did}")["tiles"][0]["action"]
    a.call("POST", "dashboards", {"name": "Mine", "tiles": [tile], "version": None}, 404, a.editor)
    a.call("PUT", f"dashboards/{did}", {"name": "Shown", "tiles": [{**tile, "action": None}], "version": 1}, 403, a.editor)
    a.call("DELETE", f"labels/{lid}")
    a.call("PUT", f"dashboards/{did}", {"name": "Shown", "tiles": [{**tile, "action": None}], "version": 1}, client=a.editor)


def test_nobody_asks_or_drafts_where_others_could_read_what_a_label_hides(a):
    top = _folder(a, "Board")
    a.action("held", top)
    a.label((), folders=[top], people=[a.person("viewer@example.com")])
    a.team(top, "viewer")
    assert a.places(a.viewer) == {"held": (top, False, False)}
    for name in ("held", "new"):
        assert "others can read" in a.action(name, top, a.viewer, 409)["detail"]
    assert "others can read" in a.call("DELETE", f"action-types/{a.actions()['held']['id']}", status=409, client=a.viewer)["detail"]
    rid = a.call("POST", "drafts", {"name": "Mine"})["id"]
    body = {"name": "held", "title": "More", "object_type_id": a.kind["Customer"], "parameters": [{"name": "note", "type": "text"}],
            "edits": [{"op": "set_property", "property": "zone", "parameter": "note"}]}
    r = a.c.put(f"/api/dg/workspaces/{a.ws}/action-types", json=body, headers={**H, "X-DataGram-Draft": rid})
    assert r.status_code == 409
    a.action("held", title="More")  # an owner changes it at once


def test_a_draft_makes_an_action_in_a_folder_and_the_folder_goes_without_it(a):
    top = _folder(a, "Sales")
    low = _folder(a, "2026", top)
    rid = a.call("POST", "drafts", {"name": "Mine"})["id"]
    body = {"name": "held", "title": "More", "object_type_id": a.kind["Customer"], "parameters": [{"name": "note", "type": "text"}],
            "edits": [{"op": "set_property", "property": "zone", "parameter": "note"}]}
    r = a.c.put(f"/api/dg/workspaces/{a.ws}/action-types?folder_id={low}", json=body, headers={**H, "X-DataGram-Draft": rid})
    assert r.status_code == 200, r.text
    assert a.actions() == {}
    a.call("POST", f"drafts/{rid}/finish")
    assert a.actions()["held"]["folder_id"] == low
    a.call("DELETE", f"folders/{low}")
    assert a.actions()["held"]["folder_id"] == top
    a.call("DELETE", f"folders/{top}")
    assert a.actions()["held"]["folder_id"] is None
    with a.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.folder_actions)).scalar() == 0


def test_what_waits_for_an_owner_is_closed_by_a_label_that_comes_later(a):
    """A new action lies in no folder before it is made, so the request says where it is going."""
    top = _folder(a, "Board")
    low = _folder(a, "Plans", top)
    a.team(top, "viewer")
    second = a.member("second@example.com", "owner")
    asked = a.action("zebra_plan", low, a.viewer)
    assert "zebra" in str(a.get("reviews", second))
    a.label((), folders=[top], people=[a.me, a.person("viewer@example.com")], keepers=[a.me])
    assert "zebra" not in str(a.get("reviews", second)) and "zebra" in str(a.get("reviews"))
    a.decide(asked, status=403, client=second)
    a.call("GET", f"reviews/{asked['review_id']}/effect", status=404, client=second)
    a.decide(asked)
    assert a.actions()["zebra_plan"]["folder_id"] == low


def test_nobody_approves_a_draft_with_a_change_that_a_label_keeps_from_them(a):
    top = _folder(a, "Board")
    a.action("zebra_plan", top)
    second = a.member("second@example.com", "owner")
    rids = {}
    for who, client in (("sent", a.editor), ("mine", second)):
        rids[who] = a.call("POST", "drafts", {"name": who}, client=client)["id"]
        a.call("POST", f"drafts/{rids[who]}/share", {"shared": True}, client=client)
        r = a.c.put(f"/api/dg/workspaces/{a.ws}/action-types", headers={**H, "X-DataGram-Draft": rids[who]}, json={
            "name": "zebra_plan", "title": "Zebra again", "object_type_id": a.kind["Customer"], "parameters": [{"name": "note", "type": "text"}],
            "edits": [{"op": "set_property", "property": "zone", "parameter": "note"}]})
        assert r.status_code == 200, r.text
    steps = lambda rid, client: [x["id"] for x in a.get(f"drafts/{rid}", client)["changes"]]  # noqa: E731
    a.call("POST", f"drafts/{rids['sent']}/finish", {"seen": steps(rids["sent"], a.editor)}, client=a.editor)
    a.label((), folders=[top], people=[a.me], keepers=[a.me])
    card = lambda client: next(x for x in a.get("reviews", client)["items"] if x["id"] == rids["sent"])  # noqa: E731
    assert "zebra" not in str(card(second)).lower()
    approve = {"decision": "approve", "seen": card(second)["seen"]}
    assert "security label" in a.call("POST", f"reviews/{rids['sent']}/resolve", approve, 403, second)["detail"]
    assert "security label" in a.call("POST", f"drafts/{rids['mine']}/finish", {"seen": steps(rids["mine"], second)}, 403, second)["detail"]
    assert a.actions()["zebra_plan"]["title"] == "zebra_plan"
    a.call("POST", f"reviews/{rids['sent']}/resolve", {**approve, "seen": card(a.c)["seen"]})
    assert a.actions()["zebra_plan"]["title"] == "Zebra again"


def test_a_viewer_who_asked_can_take_it_back_and_decides_nothing_else(a):
    top = _folder(a, "Sales")
    a.team(top, "viewer", "editor")
    mine, other = a.action("mine", top, a.viewer), a.action("other", top, a.editor)
    a.decide(mine, status=403, client=a.viewer)
    a.decide(other, "reject", 403, a.viewer)
    a.call("POST", "reviews/rv_none/resolve", {"decision": "reject"}, 403, a.viewer)
    a.decide(mine, "reject", client=a.viewer)
    assert [x["title"] for x in a.get("reviews")["items"] if x["kind"] == "definition"] and "mine" not in a.actions()
    a.decide(mine, status=409)


def test_the_audit_log_and_other_lists_do_not_name_what_is_kept(a):
    top = _folder(a, "Board")
    a.team(top, "viewer")
    a.action("zebra_plan", top, a.viewer, title="Zebra Ltd")
    line = next(x for x in a.get("audit", a.editor)["items"] if x["action"] == "definition.proposed")
    assert line["detail"] == {"title": "A change to an action"}
    a.action("zebra_rule", top, title="Zebra Ltd", edits=[{"op": "set_property", "property": "zebra_zone", "parameter": "note"}])
    a.call("PUT", "measures", {"kind": "rule", "name": "limits", "title": "Limits", "object_type_id": a.kind["Customer"],
                               "conditions": [{"property": "city", "op": "is_set"}], "aggregate": "count"})
    a.call("POST", "automations", {"rule": "limits", "action": "zebra_rule", "parameters": {"note": "x"}})
    with a.dg.rt.engine.begin() as conn:
        conn.execute(T.automations.update().values(result={"asked": 0, "refused": [{"reason": "Zebra says no"}], "problem": "Zebra Ltd was retired"}))
    second = a.member("second@example.com", "owner")
    use = f"ontology/types/{a.kind['Customer']}/usage"
    okf = lambda: str(DataGramMCP(a.dg.rt.engine, a.ws, a.dg.settings, actor="x").export({"format": "okf"})["files"])  # noqa: E731
    assert "Zebra Ltd" in str(a.get(use, second)["used_by"]) and "Zebra says no" in str(a.get("automations", second)) and "action zebra_rule" in okf()
    a.label((), folders=[top], people=[a.me], keepers=[a.me])
    assert "Zebra" not in str(a.get(use, second)["used_by"]) and "action zebra_rule" not in okf()
    seen = a.get("automations", second)["items"][0]
    assert "Zebra" not in str(seen) and seen["result"] == {"asked": 0}
    assert "Zebra says no" in str(a.get("automations")) and "of" not in str([list(x) for x in a.get(use)["used_by"]])


def test_a_rename_does_not_name_what_a_label_hides(a):
    top = _folder(a, "Board")
    a.action("zebra_plan", top, title="Zebra plan")
    a.action("open", title="Open one")
    rule = {"kind": "rule", "name": "zebra_rule", "title": "Zebra rule", "object_type_id": a.kind["Customer"], "conditions": [{"property": "zone", "op": "is_set"}], "aggregate": "count"}
    a.call("PUT", "measures", rule)
    a.call("POST", "folders/measures", {"name": "zebra_rule", "folder_id": top})
    a.run("open")  # makes the property
    a.label((), folders=[top], people=[a.me])
    got = a.call("POST", f"ontology/types/{a.kind['Customer']}/rename-property", {"property": "zone", "to": "area"}, client=a.editor)
    assert got["updated"] == ["Open one"]
    assert "Zebra" not in str(a.get("ontology", a.editor)) and "Zebra plan" in str(a.get("ontology")["versions"])


def test_a_metric_and_an_automatic_request_that_wait_follow_a_later_label(a):
    top = _folder(a, "Board")
    second = a.member("second@example.com", "owner")
    a.action("zebra_plan", top, title="Zebra plan")
    rule = {"kind": "rule", "name": "zebra_rule", "title": "Zebra rule", "object_type_id": a.kind["Customer"], "conditions": [{"property": "city", "op": "is_set"}], "aggregate": "count"}
    a.call("PUT", "measures", {**rule, "name": "limits", "title": "Limits"})
    aid = a.call("POST", "automations", {"rule": "limits", "action": "zebra_plan", "parameters": {"note": "x"}})["id"]
    a.c.patch(f"/api/dg/workspaces/{a.ws}", json={"settings": {"review_definitions": True}}, headers=H)
    asked = a.call("PUT", f"measures?folder_id={top}", rule, client=a.editor)
    rid = a.call("POST", "drafts", {"name": "pause"}, client=second)["id"]
    r = second.patch(f"/api/dg/workspaces/{a.ws}/automations/{aid}", json={"active": False}, headers={**H, "X-DataGram-Draft": rid})
    assert r.status_code == 200, r.text
    assert "Zebra rule" in str(a.get("reviews", second)) and "Zebra plan" in str(a.get(f"drafts/{rid}", second))
    a.label((), folders=[top], people=[a.me, a.person("editor@example.com")], keepers=[a.me])
    assert "Zebra" not in str(a.get("reviews", second)) and "Zebra" not in str(a.get(f"drafts/{rid}", second))
    a.call("GET", f"reviews/{asked['review_id']}/effect", status=404, client=second)
    a.decide(asked, status=403, client=second)
    a.call("POST", f"drafts/{rid}/finish", status=403, client=second)
    a.decide(asked)
