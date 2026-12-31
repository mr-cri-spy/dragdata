"""Kinds of records, metrics and rules in folders: who may change them, and what a label on the folder hides."""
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
def d(t):
    t.kind = {x["name"]: x["id"] for x in t.get("ontology")["object_types"]}
    t.type_to = lambda name, to, status=200, client=None: t.call("POST", "folders/types", {"object_type_id": t.kind[name], "folder_id": to}, status, client)
    t.measure_to = lambda name, to, status=200, client=None: t.call("POST", "folders/measures", {"name": name, "folder_id": to}, status, client)

    def metric(name, folder=None, client=None, status=200, title=None, kind="metric", **more):
        body = {"kind": kind, "name": name, "title": title or name, "object_type_id": t.kind["Customer"], "aggregate": "count", **more}
        return t.call("PUT", "measures" + (f"?folder_id={folder}" if folder else ""), body, status, client)
    t.metric = metric
    t.describe = lambda name, status=200, client=None: t.call("PATCH", f"ontology/types/{t.kind[name]}", {"description": "ours"}, status, client)
    t.measures = lambda client=None: {m["name"]: (m["folder_id"], m["may_change"]) for m in t.get("measures", client)["items"] if m["name"] != "top_limit"}
    t.types = lambda client=None: {x["name"]: (x["folder_id"], x["may_change"]) for x in t.get("ontology", client)["object_types"]}
    return t


def test_the_team_of_a_folder_changes_the_types_and_metrics_in_it(d):
    top, away = _folder(d, "Sales"), _folder(d, "Finance")
    v = d.viewer
    d.describe("Customer", 403, v)
    d.metric("mine", top, v, 403)
    d.type_to("Customer", top)
    d.team(top, "viewer")
    assert d.types(v)["Customer"] == (top, True) and d.types(d.other)["Customer"] == (top, False)
    d.describe("Customer", client=v)
    d.describe("Customer", 403, d.other)
    other = next(n for n in d.kind if n != "Customer")
    d.describe(other, 403, v)
    d.metric("mine", None, v, 403)
    d.metric("mine", away, v, 403)
    d.metric("mine", top, v)
    d.metric("mine", None, v, title="Better")  # one that is there stays where it is
    assert d.measures(v) == {"mine": (top, True)} and d.measures(d.other) == {"mine": (top, False)}
    d.metric("ours")
    d.metric("ours", top, v, 403, title="Taken over")  # it lies in no folder, whatever the request says
    d.call("DELETE", "measures/ours", status=403, client=v)
    d.measure_to("ours", top, 403, v)
    d.measure_to("mine", None, 403, v)
    d.type_to("Customer", away, 403, v)
    d.call("DELETE", "measures/mine", client=v)
    d.metric("mine", "fdr_none", status=404)
    d.team(top)
    d.describe("Customer", 403, v)


def test_the_team_gives_no_right_to_anything_else(d):
    top = _folder(d, "Sales")
    d.type_to("Customer", top)
    d.team(top, "viewer")
    v, tid = d.viewer, d.kind["Customer"]
    d.call("PUT", "ontology/types", {"name": "Depot", "key": "code"}, 403, v)
    d.call("PUT", "ontology/interfaces", {"name": "Party", "properties": [{"name": "name", "type": "text"}], "implementations": [
        {"object_type_id": tid, "properties": {"name": "name"}}]}, 403, v)
    d.call("PUT", f"ontology/types/{tid}/visibility", {"property": "city", "visible_to": "owner"}, 403, v)
    d.call("POST", "drafts", {"name": "Mine"}, 403, v)
    link = next((x for x in d.get("ontology")["link_types"] if tid in (x["source_type_id"], x["target_type_id"])
                 and x["source_type_id"] != x["target_type_id"]))
    d.call("DELETE", f"ontology/links/{link['id']}", status=403, client=v)  # its other end lies elsewhere


def test_a_folder_that_only_its_team_changes_is_closed_to_other_editors(d):
    top = _folder(d, "Board")
    d.type_to("Customer", top)
    d.metric("held", top)
    d.team(top, "viewer", only=True)
    e = d.editor
    assert d.types(e)["Customer"] == (top, False) and d.measures(e) == {"held": (top, False)}
    d.describe("Customer", 403, e)
    d.metric("held", None, e, 403)
    d.metric("new", top, e, 403)
    d.metric("new", None, e)
    d.measure_to("new", top, 403, e)
    d.type_to("Customer", None, 403, e)
    d.call("DELETE", "measures/held", status=403, client=e)
    tid = d.kind["Customer"]
    d.call("PUT", f"ontology/types/{tid}/properties", {"name": "ward", "type": "text"}, 403, e)
    d.call("POST", f"ontology/types/{tid}/rename-property", {"property": "city", "to": "town"}, 403, e)
    d.describe("Customer", client=d.viewer)
    d.describe("Customer")


def test_a_draft_and_an_approval_keep_to_the_folders(d):
    top = _folder(d, "Board")
    d.metric("held", top)
    rid = d.call("POST", "drafts", {"name": "Mine"}, client=d.editor)["id"]
    url, h = f"/api/dg/workspaces/{d.ws}/measures", {**H, "X-DataGram-Draft": rid}
    body = {"kind": "metric", "name": "held", "title": "Changed", "object_type_id": d.kind["Customer"], "aggregate": "count"}
    assert d.editor.put(url, json=body, headers=h).status_code == 200
    d.team(top, only=True)
    r = d.editor.post(f"/api/dg/workspaces/{d.ws}/drafts/{rid}/finish", headers=H)
    assert r.status_code == 409 and "team of that folder" in r.json()["detail"]
    d.label((), folders=[top], people=[d.person("editor@example.com")])
    d.team(top)
    r = d.editor.put(url, json={**body, "title": "Again"}, headers=h)
    assert r.status_code == 409 and "others can read" in r.json()["detail"]


def test_a_label_on_the_folder_hides_its_metrics(d):
    top = _folder(d, "Board")
    low = _folder(d, "Plans", top)
    d.metric("zebra_plan", low, title="Take over Zebra Ltd")
    d.metric("zebra_rule", low, title="Zebra limit", kind="rule", conditions=[{"property": "city", "op": "is_set"}])
    d.metric("zebra_gone", low)
    d.call("DELETE", "measures/zebra_gone")
    d.metric("open")
    lid = d.label((), folders=[top], people=[d.person("editor@example.com")])["id"]

    def tells(client):
        seen = d.everything(client)
        return sorted(u.split(f"{d.ws}/")[-1] for u, (_, text) in seen.items() if "zebra" in text.lower())
    assert tells(d.viewer) == [] and {"measures", "flow", "ontology", "audit"} <= set(tells(d.c)) and "measures" in tells(d.editor)
    v = d.viewer
    for path in ("measures/zebra_plan", "measures/zebra_plan/history"):
        d.call("GET", path, status=404, client=v)
        d.get(path)
    d.measure_to("zebra_plan", None, 404, v)
    d.measure_to("zebra_plan", None, 403, d.editor)  # it would open what the label covers
    d.team(top, "viewer")
    d.metric("new", low, v, 403)
    d.metric("zebra_plan", None, v, 409)
    d.call("DELETE", "measures/zebra_plan", status=404, client=v)
    d.board("Tile", None, d.editor)
    agent = DataGramMCP(d.dg.rt.engine, d.ws, d.dg.settings, actor="agent-7")
    out = str(agent.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "datagram_measures", "arguments": {}}}))
    assert "open" in out and "zebra" not in out.lower()
    d.label((), lid=lid, folders=[top], people=[d.person("viewer@example.com")])
    d.metric("new", low, v)
    assert d.measures(v).keys() == {"zebra_plan", "zebra_rule", "new", "open"} and d.measures(d.editor).keys() == {"open"}


def test_a_tile_or_a_metric_cannot_say_what_a_hidden_metric_gives(d):
    top = _folder(d, "Board")
    d.metric("zebra", top)
    tile = {"name": "Shown", "tiles": [{"kind": "number", "measure": "zebra", "title": "x"}], "version": None}
    did = d.call("POST", "dashboards", tile)["id"]
    d.label((), folders=[top])
    seen = d.get(f"dashboards/{did}", d.viewer)
    assert "value" not in seen["tiles"][0] and "label keeps" in seen["tiles"][0]["problem"] and "zebra" not in str(seen)
    assert d.get(f"dashboards/{did}")["tiles"][0]["measure"] == "zebra"
    d.call("POST", "dashboards", {**tile, "name": "Mine"}, 403, d.editor)
    d.metric("around", None, d.editor, 403, plus=["zebra"], aggregate="count")


def test_a_label_on_the_folder_closes_its_types(d):
    top = _folder(d, "Board")
    d.type_to("Customer", top)
    def seen(client=None):
        return any(o["id"] == d.ids["C1"] for o in d.get("objects?size=200", client)["items"])
    assert seen(d.viewer)
    d.label((), folders=[top])
    assert not seen(d.viewer) and seen() and any("Customer" in str(x) for x in d.get("labels")["items"])
    d.call("GET", f"objects/{d.ids['C1']}", status=404, client=d.viewer)
    d.type_to("Customer", None, 403, d.editor)
    d.type_to("Customer", None)
    assert seen(d.viewer)
    d.type_to("Customer", top)  # what is put there later is covered at once
    assert not seen(d.viewer)


def test_a_new_type_is_made_in_the_folder_and_the_folder_goes_without_it(d):
    top = _folder(d, "Sales")
    low = _folder(d, "2026", top)
    d.team(top, "viewer")
    new = {"name": "Depot", "key": "code"}
    tid = d.call("PUT", f"ontology/types?folder_id={low}", new, client=d.viewer)["id"]
    assert d.types(d.viewer)["Depot"] == (low, True)
    d.metric("deep", low)
    d.call("DELETE", f"folders/{low}")
    assert d.types()["Depot"][0] == top and d.measures()["deep"][0] == top
    d.call("DELETE", f"ontology/types/{tid}", client=d.viewer)
    d.call("DELETE", f"folders/{top}")
    assert d.measures()["deep"][0] is None
    with d.dg.rt.engine.connect() as conn:
        for table in (T.folder_types, T.folder_measures):
            assert conn.execute(sa.select(sa.func.count()).select_from(table)).scalar() == 0


def test_a_draft_can_make_something_new_in_a_folder(d):
    top = _folder(d, "Sales")
    rid = d.call("POST", "drafts", {"name": "Mine"}, client=d.editor)["id"]
    url, h = f"/api/dg/workspaces/{d.ws}", {**H, "X-DataGram-Draft": rid}
    metric = {"kind": "metric", "name": "ours", "title": "Ours", "object_type_id": d.kind["Customer"], "aggregate": "count"}
    assert d.editor.put(f"{url}/ontology/types?folder_id={top}", json={"name": "Depot", "key": "code"}, headers=h).status_code == 200
    assert d.editor.put(f"{url}/measures?folder_id={top}", json=metric, headers=h).status_code == 200
    assert "Depot" not in d.types()
    d.call("POST", f"drafts/{rid}/finish", client=d.editor)
    assert d.types()["Depot"][0] == top and d.measures()["ours"][0] == top
    d.label((), folders=[top], people=[d.person("editor@example.com")])
    d.call("PUT", f"measures?folder_id={top}", {**metric, "name": "more"}, client=d.editor)
    rid = d.call("POST", "drafts", {"name": "More"}, client=d.editor)["id"]
    r = d.editor.put(f"{url}/measures?folder_id={top}", json={**metric, "name": "again"}, headers={**H, "X-DataGram-Draft": rid})
    assert r.status_code == 409 and "others can read" in r.json()["detail"]


def test_what_a_team_asks_for_waits_for_an_owner(d):
    top = _folder(d, "Sales")
    d.type_to("Customer", top)
    d.team(top, "viewer")
    d.c.patch(f"/api/dg/workspaces/{d.ws}", json={"settings": {"review_definitions": True}}, headers=H)
    asked = d.describe("Customer", client=d.viewer)
    assert asked["proposed"]
    d.describe("Customer", 403, d.other)
    d.team(top)
    r = d.call("POST", f"reviews/{asked['review_id']}/resolve", {"decision": "approve"}, 409)
    assert "no longer" in r["detail"]
    d.team(top, "viewer")
    d.call("POST", f"reviews/{asked['review_id']}/resolve", {"decision": "approve"})
    assert next(x for x in d.get("ontology")["object_types"] if x["name"] == "Customer")["description"] == "ours"
