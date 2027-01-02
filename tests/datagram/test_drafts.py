"""Drafts: several changes that build on each other, seen before they are made, and made all together or not at all."""
from __future__ import annotations

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T

from .conftest import H, says
from .test_proposals import _measure, _open, w  # noqa: F401

BALANCE = {"name": "balance", "formula": "amount - first(paid, 0)"}


def _in(w, d, method, path, body=None, status=200, client=None):  # noqa: F811
    r = (client or w.ed).request(method, f"/api/dg/workspaces/{w.ws}/{path}", json=body or {}, headers={**H, "X-DataGram-Draft": d})
    assert r.status_code == status, r.text
    return r.json()


def _start(w, name="Quarter end", client=None):  # noqa: F811
    return w.call("POST", "drafts", {"name": name}, client=client or w.ed)["id"]


def _show(w, d, client=None):  # noqa: F811
    return w.call("GET", f"drafts/{d}", client=client or w.ed)


def _approve(w, d, status=200, client=None):  # noqa: F811
    """An owner approves the changes that are there now."""
    seen = next((x["seen"] for x in w.get("reviews")["items"] if x["id"] == d), "")
    return w.call("POST", f"reviews/{d}/resolve", {"decision": "approve", "seen": seen}, status, client)


def _finish(w, d, status=200, client=None):  # noqa: F811
    """Finish a draft that somebody else worked in too."""
    seen = [c["id"] for c in _show(w, d, client)["changes"]]
    return w.call("POST", f"drafts/{d}/finish", {"seen": seen}, status, client or w.ed)


@pytest.fixture
def d(w):  # noqa: F811
    """A formula, a metric that adds it up, and a new name for a property that the formula reads."""
    d = _start(w)
    at = f"ontology/types/{w.inv}"
    assert _in(w, d, "PUT", f"{at}/formulas", BALANCE)["drafted"]
    _in(w, d, "PUT", "measures", {**w.due, "name": "open", "title": "Open balance", "property": "balance"})
    _in(w, d, "POST", f"{at}/rename-property", {"property": "paid", "to": "received"})
    return d


def _live(w):  # noqa: F811
    t = next(t for t in w.get("ontology")["object_types"] if t["id"] == w.inv)
    return {p["name"] for p in t["properties"]}, {f["name"] for f in t["formulas"]}, {m["name"] for m in w.get("measures")["items"]}


def test_changes_build_on_each_other_and_nothing_else_moves(w, d):  # noqa: F811
    before = _live(w)
    assert "paid" in before[0] and before[1] == set() and before[2] == {"due"}
    assert _in(w, d, "GET", "measures/open")["result"]["value"] == 130
    t = next(t for t in _in(w, d, "GET", "ontology")["object_types"] if t["id"] == w.inv)
    assert "received" in {p["name"] for p in t["properties"]} and t["formulas"][0]["formula"] == "amount - first(received, 0)"
    found = _in(w, d, "POST", "explore", {"steps": [{"object_type_id": w.inv, "conditions": [{"property": "balance", "op": "gt", "value": 60}]}]})
    assert [o["title"] for o in found["objects"]] == ["I3"]
    assert _live(w) == before and _open(w) == []
    shown = _show(w, d)
    assert [c["title"] for c in shown["changes"]] == ["Add formula balance of Invoice", "Add metric Open balance", "Rename paid to received of Invoice"]
    assert shown["waits"] and shown["mine"] and shown["problem"] is None
    assert [(x["name"], x["changes"], x["status"]) for x in w.call("GET", "drafts", client=w.ed)["items"]] == [("Quarter end", 3, "draft")]


def test_an_owner_sees_the_whole_effect_and_makes_all_of_it(w, d):  # noqa: F811
    w.call("GET", f"drafts/{d}", None, 404)  # not handed in yet
    assert w.call("POST", f"drafts/{d}/finish", client=w.ed) == {"proposed": True}
    _in(w, d, "PUT", "measures", w.due, 409)
    (task,) = _open(w)
    assert task["title"] == "Quarter end: 3 changes" and len(task["payload"]["steps"]) == 3
    seen = w.get(f"reviews/{d}/effect")
    assert seen["measures"] == [{"title": "Open balance", "before": None, "after": "130", "groups_differ": False}]
    assert len(seen["examples"]) == 3 and {e["before"] for e in seen["examples"]} == {None}, seen["examples"]
    assert _in(w, d, "GET", "measures/open", client=w.c)["result"]["value"] == 130, "an owner can look around in it"
    _approve(w, d, 403, w.ed)
    _approve(w, d)
    assert _measure(w, "open")["result"]["value"] == 130 and "received" in _live(w)[0]
    log = [a for a in w.get("audit")["items"] if a["action"] in ("formula.saved", "metric.saved", "ontology.property_renamed")][:3]
    assert len(log) == 3 and all(a["detail"]["asked_by"] == "ed@example.test" for a in log)
    assert "finished" in _in(w, d, "GET", "ontology", status=409)["detail"]


def test_without_review_the_person_makes_them(w, d):  # noqa: F811
    w.call("PATCH", "", {"settings": {"review_definitions": False}})
    assert not _show(w, d)["waits"]
    assert w.call("POST", f"drafts/{d}/finish", client=w.ed) == {"applied": True}
    assert _measure(w, "open")["result"]["value"] == 130 and w.call("GET", "drafts", client=w.ed)["items"] == []


def test_taking_one_out(w, d):  # noqa: F811
    formula, metric, name = (c["id"] for c in _show(w, d)["changes"])
    assert "Open balance" in w.call("DELETE", f"drafts/{d}/changes/{formula}", None, 409, w.ed)["detail"]
    w.call("DELETE", f"drafts/{d}/changes/{metric}", client=w.ed)
    w.call("DELETE", f"drafts/{d}/changes/{formula}", client=w.ed)
    assert [c["id"] for c in _show(w, d)["changes"]] == [name] and _show(w, d)["problem"] is None
    w.call("DELETE", f"drafts/{d}/changes/{metric}", None, 404, w.ed)
    w.call("DELETE", f"drafts/{d}/changes/{name}", client=w.ed)
    assert "no changes" in w.call("POST", f"drafts/{d}/finish", None, 422, w.ed)["detail"]
    w.call("DELETE", f"drafts/{d}", client=w.ed)
    assert w.call("GET", "drafts", client=w.ed)["items"] == []


def test_the_same_definition_twice(w):  # noqa: F811
    d = _start(w)
    _in(w, d, "PUT", "measures", {**w.due, "aggregate": "avg"})
    _in(w, d, "PUT", "measures", {**w.due, "aggregate": "max"})
    one, two = _show(w, d)["changes"]
    assert two["rows"] == [["Calculation", "avg", "max"]]
    w.call("DELETE", f"drafts/{d}/changes/{one['id']}", client=w.ed)
    assert _show(w, d)["changes"][0]["rows"] == [["Calculation", "sum", "max"]]
    assert _in(w, d, "GET", "measures/due")["result"]["value"] == 200 and _measure(w)["result"]["value"] == 370


def test_when_a_definition_changes_meanwhile(w, d):  # noqa: F811
    w.call("POST", f"ontology/types/{w.inv}/rename-property", {"property": "paid", "to": "settled"})
    shown = _show(w, d)
    assert shown["problem_at"] == shown["changes"][0]["id"] and shown["problem"].startswith("Add formula balance of Invoice: ")
    _in(w, d, "GET", "ontology", status=409)
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    _approve(w, d, 409)
    assert _live(w)[1] == set(), "all or nothing"
    w.call("POST", f"drafts/{d}/take-back", client=w.ed)
    for c in shown["changes"]:
        w.call("DELETE", f"drafts/{d}/changes/{c['id']}", client=w.ed)
    assert _show(w, d)["problem"] is None


def test_a_metric_over_an_interface_that_only_the_draft_has(w):  # noqa: F811
    d = _start(w)
    _in(w, d, "PUT", "ontology/interfaces", {"name": "Owed", "properties": [{"name": "total", "type": "integer"}],
                                             "implementations": [{"object_type_id": w.inv, "properties": {"total": "amount"}}]})
    iid = _in(w, d, "GET", "ontology")["interfaces"][0]["id"]
    assert _in(w, d, "GET", "ontology")["interfaces"][0]["id"] == iid
    _in(w, d, "PUT", "measures", {**w.due, "name": "all", "title": "All owed", "object_type_id": iid, "property": "total"})
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    _approve(w, d)
    assert w.get("ontology")["interfaces"][0]["id"] == iid and _measure(w, "all")["result"]["value"] == 370


def test_who_may_do_what(w, d):  # noqa: F811
    other, viewer = w.member("other@example.test", "editor"), w.member("v@example.test", "viewer")
    for client, status in ((other, 404), (viewer, 403)):
        _in(w, d, "GET", "ontology", status=status, client=client)
        _in(w, d, "PUT", "measures", w.due, status, client)
        for method, path in (("GET", ""), ("DELETE", ""), ("POST", "/finish"), ("POST", "/take-back")):
            w.call(method, f"drafts/{d}{path}", None, status, client)
    _in(w, d, "GET", "ontology", status=404, client=w.c)  # an owner sees it once it is handed in
    w.call("GET", f"reviews/{d}/effect", None, 404)
    assert d not in str(w.get("reviews?status=all")) and d not in str(w.get("reviews?status=draft"))
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    _in(w, d, "PUT", "measures", w.due, 403, w.c)  # an owner looks, but the changes are the author's
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "paid", "visible_to": "owner"})
    for client in (w.ed, w.c):  # the author may no longer use this property, so nobody can make it for them
        assert "hidden" in _in(w, d, "GET", "measures", status=409, client=client)["detail"]
    w.call("POST", f"drafts/{d}/take-back", client=w.ed)
    w.call("DELETE", f"drafts/{d}", client=w.ed)
    assert d not in str(w.get("reviews?status=all"))
    _in(w, "rv_nothing", "GET", "ontology", status=404)


def test_limits(w, monkeypatch):  # noqa: F811
    monkeypatch.setattr("dragdata.datagram.drafts.MAX_DRAFTS", 1)
    monkeypatch.setattr("dragdata.datagram.drafts.MAX_STEPS", 1)
    d = _start(w)
    w.call("POST", "drafts", {"name": "Second"}, 409, w.ed)
    w.call("POST", "drafts", {"name": "  "}, 422, w.ed)
    _in(w, d, "PUT", "measures", {**w.due, "property": "nothing"}, 422)
    _in(w, d, "PUT", "measures", {**w.due, "aggregate": "avg"})
    _in(w, d, "PUT", "measures", {**w.due, "aggregate": "max"}, 409)


def test_what_cannot_be_drafted_is_not_made_live(w, d):  # noqa: F811
    at = f"ontology/types/{w.inv}/visibility"
    assert "Leave the draft" in _in(w, d, "PUT", at, {"property": "amount", "visible_to": "owner"}, 409, w.c)["detail"]
    _in(w, d, "PUT", "explorations", {"name": "x", "explored": {"steps": [{"object_type_id": w.inv}]}}, 409)


def test_a_draft_gives_way_to_a_real_change(w, d):  # noqa: F811
    if w.dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer")
    with w.dg.rt.engine.begin() as conn:
        conn.execute(sa.select(T.objects.c.id).where(T.objects.c.object_type_id == w.inv).with_for_update()).all()
        assert "Try again" in _in(w, d, "GET", "ontology", status=503)["detail"]
    _in(w, d, "GET", "ontology")


# --------------------------------------------------------------------------- dashboards and actions
def _board(*tiles, name="Dues", **more):
    return {"name": name, "tiles": list(tiles), **more}


def test_a_dashboard_is_built_on_what_only_the_draft_has(w, d):  # noqa: F811
    one = {"kind": "number", "measure": "open"}
    w.call("POST", "dashboards", _board(one), 404, w.ed)  # there is no such metric yet
    made = _in(w, d, "POST", "dashboards", _board(one, {"kind": "list", "object_type_id": w.inv, "columns": ["received", "balance"]}))
    assert made["drafted"]
    shown = _in(w, d, "GET", f"dashboards/{made['id']}")
    assert shown["tiles"][0]["result"]["value"] == 130 and shown["tiles"][1]["columns"] == ["received", "balance"]
    assert [b["name"] for b in _in(w, d, "GET", "dashboards")["items"]] == ["Dues"] and w.get("dashboards")["items"] == []
    _in(w, d, "PUT", f"dashboards/{made['id']}", _board(one, name="What is due", version=shown["version"]))
    first, second = _show(w, d)["changes"][-2:]
    assert first["title"] == "Add dashboard Dues" and ["Tiles", "", "open, Invoice"] in first["rows"]
    assert second["title"] == "Change dashboard What is due" and ["Tiles", "open, Invoice", "open"] in second["rows"]
    metric = next(c["id"] for c in _show(w, d)["changes"] if "metric" in c["title"])
    assert "Add dashboard Dues" in w.call("DELETE", f"drafts/{d}/changes/{metric}", None, 409, w.ed)["detail"]
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    _approve(w, d)
    live = w.get(f"dashboards/{made['id']}")
    assert (live["name"], live["version"], live["tiles"][0]["result"]["value"]) == ("What is due", 2, 130)


def test_a_dashboard_that_somebody_changed_meanwhile_is_not_overwritten(w):  # noqa: F811
    note = {"kind": "note", "text": "First"}
    bid = w.call("POST", "dashboards", _board(note), client=w.ed)["id"]
    d = _start(w)
    _in(w, d, "PUT", f"dashboards/{bid}", _board({**note, "text": "Mine"}, version=1))
    assert _show(w, d)["changes"][0]["rows"] == [["Tiles", "note", "note, with other details"]]
    w.call("PUT", f"dashboards/{bid}", _board({**note, "text": "Theirs"}, version=1), client=w.ed)
    assert "changed since" in _show(w, d)["problem"]
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    _approve(w, d, 409)
    assert w.get(f"dashboards/{bid}")["tiles"][0]["text"] == "Theirs"
    d = _start(w, "Tidy")
    _in(w, d, "DELETE", f"dashboards/{bid}")
    _in(w, d, "GET", f"dashboards/{bid}", status=404)
    _in(w, d, "DELETE", f"dashboards/{bid}", status=404)
    assert _show(w, d)["changes"][0]["title"] == "Delete dashboard Dues" and w.get(f"dashboards/{bid}")["name"] == "Dues"


def test_only_an_owner_drafts_an_action_or_opens_a_dashboard_to_limited_people(w):  # noqa: F811
    d = _start(w)
    settle = {"name": "settle", "title": "Settle it", "object_type_id": w.inv, "edits": [{"op": "set_property", "property": "paid", "parameter": "paid"}],
              "parameters": [{"name": "paid", "type": "number"}]}
    _in(w, d, "PUT", "action-types", settle, 403)
    _in(w, d, "POST", "dashboards", _board({"kind": "note", "text": "x"}, for_limited=True), 403)
    assert _show(w, d)["changes"] == []


def test_an_action_on_a_property_that_only_the_draft_has(w):  # noqa: F811
    d = _start(w, client=w.c)
    _in(w, d, "POST", f"ontology/types/{w.inv}/rename-property", {"property": "paid", "to": "received"}, client=w.c)
    settle = {"name": "settle", "title": "Settle it", "object_type_id": w.inv, "edits": [{"op": "set_property", "property": "received", "parameter": "amount"}],
              "parameters": [{"name": "amount", "type": "number"}]}
    made = _in(w, d, "PUT", "action-types", settle, client=w.c)
    board = _in(w, d, "POST", "dashboards", _board({"kind": "list", "object_type_id": w.inv, "action": "settle"}), client=w.c)["id"]
    assert [a["id"] for a in _in(w, d, "GET", "action-types", client=w.c)["items"]] == [made["id"]] and w.get("action-types")["items"] == []
    shown = _show(w, d, w.c)["changes"][1]
    assert shown["title"] == "Add action Settle it" and ["What it does", "", "sets received"] in shown["rows"] and ["Inputs", "", "amount"] in shown["rows"]
    oid = w.call("POST", "explore", {"steps": [{"object_type_id": w.inv}]})["objects"][0]["id"]
    assert "Leave the draft" in _in(w, d, "POST", "action-types/settle/runs", {"object_id": oid, "parameters": {"amount": 5}}, 409, w.c)["detail"]
    assert w.call("POST", f"drafts/{d}/finish") == {"applied": True}
    assert w.get("action-types")["items"][0]["id"] == made["id"] and w.get(f"dashboards/{board}")["tiles"][0]["action"] == "settle"
    d = _start(w, "Without it", w.c)
    _in(w, d, "DELETE", f"action-types/{made['id']}", client=w.c)
    assert _in(w, d, "GET", "action-types", client=w.c)["items"] == [] and len(w.get("action-types")["items"]) == 1
    assert _show(w, d, w.c)["changes"][0]["title"] == "Retire action Settle it"
    w.call("POST", f"drafts/{d}/finish")
    assert w.get("action-types")["items"] == []


def test_a_drafted_action_keeps_its_number_when_somebody_adds_the_same_property(w):  # noqa: F811
    def action(name):
        return {"name": name, "title": f"Say {name}", "object_type_id": w.inv, "edits": [{"op": "set_property", "property": "score", "parameter": "points"}],
                "parameters": [{"name": "points", "type": "number"}]}
    d = _start(w, client=w.c)
    made = _in(w, d, "PUT", "action-types", action("later"), client=w.c)["id"]
    w.call("PUT", "action-types", action("sooner"))
    assert made in {a["id"] for a in _in(w, d, "GET", "action-types", client=w.c)["items"]}
    _in(w, d, "DELETE", f"action-types/{made}", client=w.c)


# --------------------------------------------------------------------------- functions in code and automatic requests
FEE = 'def fee(amount: number) -> number:\n    """What a late payer owes on top."""\n    return round(amount * {}, 2)'


def _fee(rate, gives, replaces=0):
    return {"code": FEE.format(rate), "examples": [{"given": [100], "gives": gives}], "replaces": replaces}


def test_a_function_and_what_calls_it_are_worked_out_in_a_draft(w):  # noqa: F811
    w.call("PUT", "functions", _fee(0.1, 10))
    w.call("PUT", f"ontology/types/{w.inv}/formulas", {"name": "extra", "formula": "fee(amount)"})
    w.call("PUT", "measures", {**w.due, "name": "extra", "title": "On top", "property": "extra"})
    _in(w, _start(w), "PUT", "functions", _fee(0.2, 20, 1), 403)
    d = _start(w, client=w.c)
    _in(w, d, "PUT", "functions", _fee(0.2, 10, 1), 422, w.c)
    _in(w, d, "PUT", "functions", _fee(0.2, 20, 1), client=w.c)
    two = "def twice(amount: number) -> number:\n    return fee(amount) * 2"
    _in(w, d, "PUT", "functions", {"code": two, "examples": [{"given": [100], "gives": 40}]}, client=w.c)
    assert [(f["name"], f["version"]) for f in _in(w, d, "GET", "functions", client=w.c)["items"]] == [("fee", 2), ("twice", 1)]
    assert _in(w, d, "POST", "functions/twice/ask", {"inputs": {"amount": 10}}, client=w.c)["value"] == 4
    assert _in(w, d, "GET", "measures/extra", client=w.c)["result"]["value"] == 74 and _measure(w, "extra")["result"]["value"] == 37
    first, second = _show(w, d, w.c)["changes"]
    assert first["title"] == "Change function fee" and first["rows"][0] == ["Code", "    return round(amount * 0.1, 2)", "    return round(amount * 0.2, 2)"]
    assert second["title"] == "Add function twice" and second["rows"][1] == ["Examples", "", "1"]
    assert "Add function twice" in w.call("DELETE", f"drafts/{d}/changes/{first['id']}", None, 409)["detail"]
    assert w.get(f"reviews/{d}/effect")["measures"] == [{"title": "On top", "before": "37", "after": "74", "groups_differ": False}]
    _in(w, d, "DELETE", "functions/twice?version=1", client=w.c)
    w.call("POST", f"drafts/{d}/finish")
    assert [(f["name"], f["version"]) for f in w.get("functions")["items"]] == [("fee", 2)] and _measure(w, "extra")["result"]["value"] == 74
    d = _start(w, "Later", w.c)
    _in(w, d, "PUT", "functions", _fee(0.3, 30, 2), client=w.c)
    w.call("PUT", "functions", _fee(0.4, 40, 2))
    assert "changed since" in _show(w, d, w.c)["problem"]


def test_an_automatic_request_waits_for_the_draft_with_its_rule_and_action(w):  # noqa: F811
    from dragdata.datagram import automations as AU
    d = _start(w, client=w.c)
    rule = {"kind": "rule", "name": "big", "title": "Big invoices", "object_type_id": w.inv, "conditions": [{"property": "amount", "op": "gte", "value": 100}]}
    chase = {"name": "chase", "title": "Chase it", "object_type_id": w.inv, "edits": [{"op": "set_property", "property": "status", "parameter": "to"}],
             "parameters": [{"name": "to", "type": "text"}]}
    auto = {"rule": "big", "action": "chase", "parameters": {"to": "chased"}}
    _in(w, d, "PUT", "measures", rule, client=w.c)
    _in(w, d, "PUT", "action-types", chase, client=w.c)
    assert _in(w, d, "POST", "automations/preview", auto, client=w.c)["matching"] == 2
    aid = _in(w, d, "POST", "automations", auto, client=w.c)["id"]
    _in(w, d, "POST", "automations", auto, 409, w.c)
    assert _in(w, d, "GET", "automations", client=w.c)["items"][0]["rule"] == "Big invoices" and w.get("automations")["items"] == []
    assert AU.check_one(w.dg.rt.engine) is None, "nothing is asked for from inside a draft"
    made = _show(w, d, w.c)["changes"][2]
    assert made["title"] == "Add automatic request Big invoices: Chase it" and made["rows"][2] == ["Inputs", "", "to: chased"]
    w.call("POST", f"drafts/{d}/finish")
    assert AU.check_one(w.dg.rt.engine) == aid and w.get("automations")["items"][0]["waiting"] == 2
    d = _start(w, "Quiet", w.c)
    _in(w, d, "PATCH", f"automations/{aid}", {"active": False}, client=w.c)
    assert not _in(w, d, "GET", "automations", client=w.c)["items"][0]["active"] and w.get("automations")["items"][0]["active"]
    assert "Leave the draft" in _in(w, d, "POST", f"automations/{aid}/check", status=409, client=w.c)["detail"]
    _in(w, d, "DELETE", f"automations/{aid}", client=w.c)
    assert [c["title"] for c in _show(w, d, w.c)["changes"]] == ["Pause automatic request Big invoices: Chase it", "Delete automatic request Big invoices: Chase it"]
    w.call("POST", f"drafts/{d}/finish")
    assert w.get("automations")["items"] == []
    assert {"automation.created", "automation.paused", "automation.deleted"} <= {a["action"] for a in w.get("audit")["items"]}


def test_an_editor_cannot_put_an_automatic_request_in_a_draft(w):  # noqa: F811
    d = _start(w)
    _in(w, d, "GET", "automations", status=403)
    _in(w, d, "POST", "automations", {"rule": "a", "action": "b"}, 403)
    _in(w, d, "PATCH", "automations/aut_x", {"active": True}, 403)


# --------------------------------------------------------------------------- several people in one draft
def test_other_editors_work_in_a_shared_draft(w, d):  # noqa: F811
    other, viewer = w.member("other@example.test", "editor"), w.member("v@example.test", "viewer")
    w.call("POST", f"drafts/{d}/share", {"shared": True}, 404, other)
    w.call("POST", f"drafts/{d}/share", {"shared": True}, client=w.ed)
    assert [(x["mine"], x["by_email"]) for x in w.call("GET", "drafts", client=other)["items"]] == [(False, "ed@example.test")]
    w.call("GET", f"drafts/{d}", None, 403, viewer)
    assert _in(w, d, "GET", "measures/open", client=other)["result"]["value"] == 130
    _in(w, d, "PUT", "measures", {**w.due, "name": "most", "title": "Largest", "aggregate": "max", "property": "balance"}, client=other)
    shown = _show(w, d, other)
    assert [c["by_email"] for c in shown["changes"]] == ["ed@example.test"] * 3 + ["other@example.test"]
    assert (shown["mine"], shown["works"], shown["decides"], shown["shared"]) == (False, True, False, True)
    w.call("GET", f"reviews/{d}/effect", client=other)
    for method, path, body in (("DELETE", "", None), ("POST", "/finish", None), ("POST", "/take-back", None), ("POST", "/share", {"shared": False})):
        assert "Only the person who made this draft" in w.call(method, f"drafts/{d}{path}", body, 403, other)["detail"]
    metric = shown["changes"][1]["id"]
    w.call("DELETE", f"drafts/{d}/changes/{metric}", client=other)
    assert [c["by_email"] for c in _show(w, d)["changes"]] == ["ed@example.test"] * 2 + ["other@example.test"], "each keeps who made it"
    w.call("POST", f"drafts/{d}/share", {"shared": False}, client=w.ed)
    w.call("GET", f"drafts/{d}", None, 404, other)
    _finish(w, d)
    _approve(w, d)
    asked = {a["detail"]["asked_by"] for a in w.get("audit")["items"] if (a["detail"] or {}).get("asked_by")}
    assert asked == {"ed@example.test", "other@example.test"} and _measure(w, "most")["result"]["value"] == 70


def test_an_editor_cannot_finish_what_an_owner_added(w):  # noqa: F811
    w.call("PATCH", "", {"settings": {"review_definitions": False}})
    d = _start(w)
    w.call("POST", f"drafts/{d}/share", {"shared": True}, client=w.ed)
    _in(w, d, "PUT", "measures", {**w.due, "aggregate": "max"})
    assert not _show(w, d)["waits"]
    settle = {"name": "settle", "title": "Settle it", "object_type_id": w.inv, "edits": [{"op": "set_property", "property": "paid", "parameter": "amount"}],
              "parameters": [{"name": "amount", "type": "number"}]}
    _in(w, d, "PUT", "action-types", settle, client=w.c)
    mine, theirs = _show(w, d)["changes"]
    assert _in(w, d, "GET", "action-types")["items"] == [], "nor on the pages that show the draft"
    assert [a["title"] for a in _in(w, d, "GET", "action-types", client=w.c)["items"]] == ["Settle it"]
    assert mine["title"] == "Change metric Still to pay" and (theirs["title"], theirs["rows"]) == ("A change to an action", [])
    assert _show(w, d, w.c)["changes"][1]["title"] == "Add action Settle it" and _show(w, d)["waits"]
    assert _finish(w, d) == {"proposed": True} and w.get("action-types")["items"] == []
    assert "Settle" not in str(w.call("GET", "reviews", client=w.ed)) and "Settle it" in str(w.get("reviews"))
    _approve(w, d, 403, w.ed)
    _approve(w, d)
    assert w.get("action-types")["items"][0]["title"] == "Settle it"


def test_an_owner_finishes_a_shared_draft_of_somebody_who_left(w, d):  # noqa: F811
    w.call("POST", f"drafts/{d}/share", {"shared": True}, client=w.ed)
    uid = next(m["id"] for m in w.get("members")["items"] if m["email"] == "ed@example.test")
    w.call("DELETE", f"members/{uid}")
    assert "no longer an editor" in _show(w, d, w.c)["problem"]
    for c in _show(w, d, w.c)["changes"]:
        w.call("DELETE", f"drafts/{d}/changes/{c['id']}")
    _in(w, d, "PUT", "measures", {**w.due, "aggregate": "max"}, client=w.c)
    assert w.call("POST", f"drafts/{d}/finish") == {"applied": True} and _measure(w)["result"]["value"] == 200


def test_two_people_add_at_the_same_time(w, monkeypatch):  # noqa: F811
    from dragdata.datagram import drafts as DR
    d = _start(w)
    w.call("POST", f"drafts/{d}/share", {"shared": True}, client=w.ed)
    real, busy = DR._replace, [True]

    def slow(*args):
        if busy.pop() if busy else False:
            _in(w, d, "PUT", "measures", {**w.due, "aggregate": "max"}, client=w.c)
        real(*args)
    monkeypatch.setattr(DR, "_replace", slow)
    _in(w, d, "PUT", "measures", {**w.due, "name": "two", "aggregate": "avg"})
    assert [c["by_email"] for c in _show(w, d)["changes"]][1] == "ed@example.test" and len(_show(w, d)["changes"]) == 2


def test_an_owner_approves_what_they_looked_at(w, d):  # noqa: F811
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    (task,) = _open(w)
    assert not any("seen" in x for x in w.get("reviews", w.ed)["items"]), "only an owner approves"
    w.call("POST", f"drafts/{d}/take-back", client=w.ed)
    _in(w, d, "PUT", "measures", {**w.due, "name": "more", "title": "Something else"})
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    assert "changed since you opened it" in str(w.call("POST", f"reviews/{d}/resolve", {"decision": "approve", "seen": task["seen"]}, 409))
    assert "more" not in _live(w)[2]
    (now,) = _open(w)
    assert now["id"] == task["id"] and now["seen"] != task["seen"]
    w.call("POST", f"reviews/{d}/resolve", {"decision": "approve", "seen": now["seen"]})
    assert {"open", "more"} <= _live(w)[2]

def test_an_approval_says_what_was_looked_at(w, d):  # noqa: F811
    w.call("POST", f"drafts/{d}/finish", client=w.ed)
    assert "looked at" in str(w.call("POST", f"reviews/{d}/resolve", {"decision": "approve"}, 409)) and len(_open(w)) == 1
    w.call("POST", f"reviews/{d}/resolve", {"decision": "reject"})


def test_who_finishes_a_shared_draft_has_seen_what_others_added(w):  # noqa: F811
    d = _start(w, client=w.c)
    w.call("POST", f"drafts/{d}/share", {"shared": True})
    _in(w, d, "PUT", "measures", {**w.due, "aggregate": "max"}, client=w.c)
    seen = [c["id"] for c in _show(w, d, w.c)["changes"]]
    _in(w, d, "PUT", "measures", {**w.due, "name": "two", "aggregate": "avg"})
    for body in ({"seen": seen}, None):
        assert "changed since you opened it" in w.call("POST", f"drafts/{d}/finish", body, 409)["detail"]
    assert "two" not in _live(w)[2]
    assert _finish(w, d, client=w.c) == {"applied": True} and "two" in _live(w)[2]


def test_what_an_owner_prepares_of_an_action_stays_with_owners(w):  # noqa: F811
    act = {"name": "settle", "title": "Settle it", "object_type_id": w.inv, "edits": [{"op": "set_property", "property": "paid", "parameter": "amount"}],
           "parameters": [{"name": "amount", "type": "number"}]}
    w.call("PUT", "action-types", act)
    was = w.get("action-types", w.ed)["items"]
    d = _start(w, client=w.c)
    w.call("POST", f"drafts/{d}/share", {"shared": True})
    _in(w, d, "PUT", "action-types", {**act, "title": "Write it off"}, client=w.c)
    assert _in(w, d, "GET", "action-types", client=w.c)["items"][0]["title"] == "Write it off"
    assert _in(w, d, "GET", "action-types")["items"] == was


def test_what_goes_wrong_does_not_tell_a_hidden_format(w):  # noqa: F811
    from dragdata.datagram import proposals as P
    from dragdata.datagram.visibility import View
    step = {"id": "st_1", "op": "format_property", "at": w.inv, "was": {"no": "longer"}, "title": "Show amount of Invoice", "rows": [],
            "body": {"property": "amount", "style": "number"}}
    with w.dg.rt.engine.connect() as conn:
        ed = next(m for m in w.get("members")["items"] if m["email"] == "ed@example.test")
        task = {"payload": {"by": ed["id"], "by_email": ed["email"], "name": "x", "steps": [step]}}
        for view, said in ((View.load(conn, w.ws, "editor", ed["id"]), "Show amount of Invoice: "), (View({w.inv: {"amount"}}), "can no longer be made")):
            with pytest.raises(P.StepError) as e:
                P.make_all(conn, w.ws, task, reader="editor", view=view)
            assert said in str(e.value)


def test_the_format_of_a_hidden_property_stays_hidden_under_a_new_name(w):  # noqa: F811
    w.call("PUT", f"ontology/types/{w.inv}/visibility", {"property": "amount", "visible_to": "owner"})
    d = _start(w, client=w.c)
    w.call("POST", f"drafts/{d}/share", {"shared": True})
    at, red = f"ontology/types/{w.inv}", {"style": "number", "colors": [{"op": "above", "value": "12345", "color": "red"}]}
    _in(w, d, "POST", f"{at}/rename-property", {"property": "amount", "to": "billed"}, client=w.c)
    _in(w, d, "PUT", f"{at}/format", {**red, "property": "billed"}, client=w.c)
    _in(w, d, "PUT", f"{at}/format", {**red, "property": "paid"}, client=w.c)
    titles = [c["title"] for c in _show(w, d)["changes"]]
    assert titles[1] == "A change to how a property is shown" and "paid" in titles[2] and _show(w, d)["changes"][2]["rows"]
    assert "12345" in str(_show(w, d)["changes"][2]) and not says("12345", _show(w, d)["changes"][1]), "what is not hidden is told"
    assert "12345" in str(_show(w, d, w.c)["changes"][1]), "an owner sees it"
    billed = next(p for t in _in(w, d, "GET", "ontology")["object_types"] for p in t["properties"] if p["name"] == "billed")
    assert "format" not in billed


def test_what_a_private_action_adds_to_a_type_stays_private(w):  # noqa: F811
    d = _start(w, client=w.c)
    w.call("POST", f"drafts/{d}/share", {"shared": True})

    def action(name, prop):
        return {"name": name, "title": name, "object_type_id": w.inv, "edits": [{"op": "set_property", "property": prop, "parameter": "given"}], "parameters": [{"name": "given", "type": "text"}]}
    before = _in(w, d, "GET", "ontology")
    _in(w, d, "PUT", "action-types", action("private_action", "private_result"), client=w.c)
    _in(w, d, "PUT", "action-types", action("second_action", "told_result"), client=w.c)
    after = _in(w, d, "GET", "ontology")
    assert "private" not in str(after) and "told_result" not in str(after)
    assert [v["id"] for v in after["versions"]] == [v["id"] for v in before["versions"]]
    _in(w, d, "POST", f"ontology/types/{w.inv}/rename-property", {"property": "told_result", "to": "outcome"}, client=w.c)
    after = _in(w, d, "GET", "ontology")
    p = next(p for t in after["object_types"] if t["id"] == w.inv for p in t["properties"] if p["name"] == "outcome")
    assert p["sources"] == [] and "private" not in str(after) and "second_action" not in str(after)
    assert "second_action" not in str(w.call("GET", f"reviews/{d}/effect", client=w.ed))
    assert "second_action" in str(w.call("GET", f"reviews/{d}/effect"))
    assert "private_result" in str(_in(w, d, "GET", "ontology", client=w.c)), "an owner sees all of it"
