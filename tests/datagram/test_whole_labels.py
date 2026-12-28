"""Labels on whole kinds of records, names included, and on a whole workspace."""
from __future__ import annotations

import json
import re

import pytest
import sqlalchemy as sa

from dragdata.datagram import ai, webhooks
from dragdata.datagram import db as T
from dragdata.datagram.mcp_server import PART_TOOLS, TOOLS, DataGramMCP

from .test_combine import CUS, Work
from .test_visibility import Seeded

ANY = {t["name"]: {} for t in TOOLS}


@pytest.fixture
def s(dg):
    s = Seeded(dg, "viewer")
    s.viewer, s.editor = s.member("viewer@example.com", "viewer"), s.member("editor@example.com", "editor")
    s.person = lambda email: next(m["id"] for m in s.get("members")["items"] if m["email"] == email)
    s.order = next(t["id"] for t in s.get("ontology")["object_types"] if t["name"] == "Order")

    def label(types=None, people=(), lid=None, status=200, client=None, **more):
        return s.call("PUT", "labels", {"id": lid, "name": "Clients", "types": [s.type_id] if types is None else types, "people": list(people), **more}, status, client)
    s.label = label
    names = [o["title"] for o in s.get("objects?size=200")["items"] if o["type"] == "Customer"]
    s.secret = re.compile("|".join([*map(re.escape, names), *s.ids.values(), r"\bC[1-9]\b", "Customer"]))
    return s


def _tells(s, seen):
    return sorted(u.split(f"{s.ws}/")[-1] for u, (code, text) in seen.items() if code == 200 and s.secret.search(text))


def _agent(s, tool, **args):
    r = DataGramMCP(s.dg.rt.engine, s.ws, s.dg.settings, actor="agent-7").handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})["result"]
    return r.get("isError", False), json.dumps(r)


def test_no_route_tells_that_the_records_are_there(s):
    before = s.everything(s.viewer)
    assert len(_tells(s, before)) > 10
    lid = s.label()["id"]
    for who in (s.viewer, s.editor):
        seen = s.everything(who)
        assert _tells(s, seen) == [] and {code for code, _ in seen.values()} <= {200, 403, 404, 422}
    assert _tells(s, s.everything(s.c))  # the owner still sees them
    assert {o["type"] for o in s.get("objects?size=200", s.viewer)["items"]} == {"Order"}
    about = s.get("", s.viewer)
    assert about["limited"] and [t["name"] for t in about["sees"]] == ["Order"]
    s.call("GET", f"objects/{s.ids['C1']}", status=404, client=s.viewer)
    order = next(o["id"] for o in s.get("objects?size=200", s.viewer)["items"])
    d = s.get(f"objects/{order}", s.viewer)
    assert d["links"] == [] and not s.secret.search(json.dumps(d))
    s.label(lid=lid, people=[s.person("viewer@example.com")])
    assert _tells(s, s.everything(s.viewer)) == _tells(s, before)
    s.call("DELETE", f"labels/{lid}")
    assert not s.get("", s.editor)["limited"]


def test_who_is_kept_out_reads_the_rest_and_changes_nothing(s):
    s.call("PUT", "measures", {"kind": "metric", "name": "orders", "title": "Orders placed", "object_type_id": s.order, "aggregate": "count"})
    s.label()
    assert [(m["name"], m["result"]["value"]) for m in s.get("measures", s.viewer)["items"]] == [("orders", len(s.get("objects?size=200", s.viewer)["items"]))]
    assert s.call("POST", "explore", {"steps": [{"object_type_id": s.order}]}, client=s.viewer)["total"]
    s.call("POST", "explore", {"steps": [{"object_type_id": s.type_id}]}, 404, s.viewer)
    assert {n["type"] for n in s.get("graph", s.viewer)["nodes"]} == {"Order"}
    order = s.get("objects?size=200", s.viewer)["items"][0]["id"]
    s.call("POST", f"objects/{order}/properties", {"property": "note", "value": "x"}, 403, s.editor)


def test_the_whole_workspace_also_what_comes_later(s):
    s.label(types=["*"])
    s.dg.upload(s.ws, [("desks.csv", b"desk_id,desk_name\nD1,Window seat\n")])
    seen = s.everything(s.editor)
    assert _tells(s, seen) == [] and not [u for u, (_, text) in seen.items() if "Window seat" in text or '"Desk"' in text]
    assert s.get("objects", s.editor)["total"] == 0 and s.get("", s.editor)["sees"] == []
    assert s.get("labels")["items"][0]["types"] == ["*"] and "Desk" in s.get("labels")["items"][0]["whole"]
    assert "Window seat" in json.dumps(s.get("objects?size=200"))


def test_agents_get_what_is_left_one_record_at_a_time(s):
    assert not _agent(s, "datagram_sql")[0] and "Asha" in _agent(s, "datagram_search", query="asha")[1]
    s.label()
    order = next(o["id"] for o in s.get("objects?size=200")["items"] if o["type"] == "Order")
    for tool, args in (("datagram_ontology", {}), ("datagram_search", {"query": "asha"}), ("datagram_search", {"query": "O1"}),
                       ("datagram_get_object", {"object_id": order}), ("datagram_neighbors", {"object_id": order, "depth": 3})):
        failed, text = _agent(s, tool, **args)
        assert not failed and not s.secret.search(text.replace('"query": "asha"', "")), tool
    for tool, args in (("datagram_get_object", {"object_id": s.ids["C1"]}), ("datagram_neighbors", {"object_id": s.ids["C1"]}),
                       ("datagram_search", {"query": "asha", "type": "Customer"})):
        failed, text = _agent(s, tool, **args)
        assert failed and "Asha" not in text, tool
    given = {"datagram_path": {"source_id": order, "target_id": order}, "datagram_lineage": {"object_id": order}, "datagram_ask": {"question": "How many customers"},
             "datagram_propose_change": {"title": "Change it", "change": "other", "rationale": "Because it is so"},
             "datagram_usage": {"type": "Customer"}, "datagram_submit_action": {"action": "raise_limit", "rationale": "Because it is so"}}
    for tool in ANY.keys() - PART_TOOLS:
        failed, text = _agent(s, tool, **given.get(tool, {}))
        assert failed and "security label" in text and not re.search("Asha|Bharat", text), tool


def test_other_systems_and_ai_services_hear_nothing_of_them(s, monkeypatch):
    sent = []
    monkeypatch.setattr(ai, "provider_status", lambda settings: {"configured": True})
    monkeypatch.setattr(ai, "_external_summary", lambda settings, q, result: sent.append(str(result)) or "ok")
    s.call("PATCH", "", {"settings": {"external_ai": True}})
    with s.dg.rt.engine.begin() as conn:
        conn.execute(T.webhooks.insert().values(id="wh_1", workspace_id=s.ws, name="CRM", url="https://example.com/x", events=["action.applied"],
                                                active=True, ciphertext="x", created_by=None, created_at=T.now()))
        run = conn.execute(sa.select(T.action_runs.c.id)).scalars().first()
        webhooks.run_changed(conn, s.ws, run, "action.applied")
        assert conn.execute(sa.select(sa.func.count()).select_from(T.webhook_deliveries)).scalar() == 1
    s.call("POST", "ask", {"question": "Asha Traders", "use_ai": True})
    assert len(sent) == 1
    s.label()
    with s.dg.rt.engine.begin() as conn:
        webhooks.run_changed(conn, s.ws, run, "action.applied")
        assert conn.execute(sa.select(sa.func.count()).select_from(T.webhook_deliveries)).scalar() == 1
    assert "Asha" in json.dumps(s.call("POST", "ask", {"question": "Asha Traders", "use_ai": True})) and len(sent) == 1


def test_an_owner_who_is_kept_out_still_runs_the_workspace(s):
    me = s.person(next(m["email"] for m in s.get("members")["items"] if m["role"] == "owner"))
    other = s.member("second@example.com", "owner")
    lid = s.label(keepers=[me], people=[me])["id"]
    assert _tells(s, {u: x for u, x in s.everything(other).items() if not re.search(r"/(labels|ontology|members)$", u)}) == []
    for path in ("labels", "members", "ontology", "groups", "webhooks"):
        s.call("GET", path, client=other)
    (theirs,) = other.get("/api/dg/workspaces").json()["items"]
    assert theirs["limited"] and theirs["settings"]["auto_apply_deterministic"]  # Administration shows them as they are
    s.call("GET", f"ontology/types/{s.type_id}/values?property=name", status=403, client=other)  # the names themselves
    s.label(lid=lid, status=403, client=other)
    s.call("GET", f"ontology/types/{s.type_id}/values?property=name")


def test_a_reason_opens_the_records_for_a_while(s):
    lid = s.label(reason_hours=1)["id"]
    s.call("GET", f"objects/{s.ids['C1']}", status=404)
    assert "Say why" in s.call("GET", "files", status=403)["detail"]
    s.call("POST", f"labels/{lid}/open", {"reason": "Calling them back"})
    s.call("GET", f"objects/{s.ids['C1']}")
    s.call("GET", "files")


def test_a_limit_and_a_label_count_together(s):
    uid = s.person("viewer@example.com")
    s.call("PUT", f"members/{uid}/limit", {"sees": [{"object_type_id": s.type_id, "property": "city", "values": ["Pune"]},
                                                   {"object_type_id": s.order, "property": None, "values": []}]})
    assert "Customer" in {o["type"] for o in s.get("objects", s.viewer)["items"]}
    lid = s.label()["id"]
    assert {o["type"] for o in s.get("objects", s.viewer)["items"]} == {"Order"}
    s.label(lid=lid, people=[uid])
    got = s.get("objects?size=200", s.viewer)["items"]
    assert {o["type"] for o in got} == {"Order", "Customer"} and all(o["properties"]["city"] == "Pune" for o in got if o["type"] == "Customer")


def test_what_a_label_covers_is_said_and_mistakes_are_refused(s):
    s.label(types=["ot_none"], status=404)
    lid = s.label()["id"]
    item = s.get("labels")["items"][0]
    assert item["types"] == [s.type_id] and item["whole"] == ["Customer"] and not [c for c in item["covers"] if c["type"] == "Customer"]
    s.call("PUT", "labels", {"id": lid, "name": "Clients", "people": []})  # without the field they stay
    assert s.get("labels")["items"][0]["types"] == [s.type_id]
    before = [o["title"] for o in s.get("objects?size=200")["items"]]
    s.label(lid=lid, types=[])
    assert not s.get("", s.viewer)["limited"] and [o["title"] for o in s.get("objects?size=200")["items"]] == before


def test_a_kind_that_was_made_by_hand_can_still_be_deleted_with_its_label(s):
    s.call("PUT", "ontology/types", {"name": "Site", "key": "siteId", "properties": [{"name": "area"}]})
    tid = next(t["id"] for t in s.get("ontology")["object_types"] if t["name"] == "Site")
    s.label(types=[tid])
    s.call("DELETE", f"ontology/types/{tid}")
    assert s.get("labels")["items"][0]["types"] == []


def test_a_metric_that_was_given_is_not_named_once_a_label_closes_what_it_is_about(s):
    uid = s.person("viewer@example.com")
    s.call("PUT", "measures", {"kind": "metric", "name": "clients", "title": "Clients we have", "object_type_id": s.type_id, "aggregate": "count"})
    s.call("PUT", "measures", {"kind": "metric", "name": "orders", "title": "Orders placed", "object_type_id": s.order, "aggregate": "count"})
    every = {"sees": [{"object_type_id": t, "property": None, "values": []} for t in (s.type_id, s.order)]}
    s.call("PUT", f"members/{uid}/limit", {**every, "measures": ["clients", "orders"]})
    assert {m["name"] for m in s.get("measures", s.viewer)["items"]} == {"clients", "orders"}
    s.label()
    assert {m["name"] for m in s.get("measures", s.viewer)["items"]} == {"orders"}


def test_a_metric_about_an_interface_counts_the_kinds_that_are_left(s):
    party = s.call("PUT", "ontology/interfaces", {"name": "Thing", "properties": [{"name": "label", "type": "decimal"}], "implementations": [
        {"object_type_id": s.type_id, "properties": {"label": "creditLimit"}}, {"object_type_id": s.order, "properties": {"label": "amount"}}]})["id"]
    s.call("PUT", "measures", {"kind": "metric", "name": "things", "title": "Things", "object_type_id": party, "aggregate": "count"})
    s.label()
    n = s.get("objects?size=200", s.viewer)["total"]
    assert [(m["name"], m["result"]["value"]) for m in s.get("measures", s.viewer)["items"]] == [("things", n)]


def test_what_waits_to_be_sent_is_held_back_by_a_label_that_came_later(s):
    sent = []

    def send(answer=200):
        with s.dg.rt.engine.begin() as conn:
            conn.execute(T.webhook_deliveries.update().where(T.webhook_deliveries.c.status == "pending").values(next_attempt_at=T.now()))
        mid = webhooks.deliver_one(s.dg.rt.engine, s.dg.settings, lambda url, body, headers: sent.append(json.loads(body)) or answer)
        with s.dg.rt.engine.connect() as conn:
            return conn.execute(sa.select(T.webhook_deliveries.c.status, T.webhook_deliveries.c.last_error).where(T.webhook_deliveries.c.id == mid)).one()
    s.dg.rt.worker.stop()
    s.call("POST", "webhooks", {"name": "CRM", "url": "https://hooks.example.com/in", "events": ["action.applied"]})
    s.call("PUT", f"ontology/types/{s.type_id}/visibility", {"property": "creditLimit", "visible_to": "viewer"})
    run = s.call("POST", "action-types/raise_limit/runs", {"object_id": s.ids["C3"], "parameters": {"limit": 48299}})
    if run.get("review_task_id"):
        s.call("POST", f"reviews/{run['review_task_id']}/resolve", {"decision": "approve"})
    assert send(500).status == "pending" and sent[-1]["data"]["changes"][0]["value"] == 48299
    s.call("PUT", f"ontology/types/{s.type_id}/visibility", {"property": "creditLimit", "visible_to": "owner"})
    assert send(500).status == "pending" and sent[-1]["data"]["changes"] == [{"op": "set_property", "property": "creditLimit", "hidden": True}]
    s.label()
    assert send() == ("failed", webhooks.WITHHELD) and len(sent) == 2


def test_what_an_owner_chose_is_still_told_when_the_whole_kind_is_covered(s):
    lid = s.label(types=[], properties=[{"object_type_id": s.type_id, "property": "phone"}])["id"]
    s.label(lid=lid, properties=[{"object_type_id": s.type_id, "property": "phone"}])
    item = s.get("labels")["items"][0]
    assert [(c["property"], c["chosen"]) for c in item["covers"] if c["type"] == "Customer"] == [("phone", True)] and "Customer" in item["whole"]


def test_a_combined_table_that_names_its_records_after_them_is_closed_at_once(dg):
    dg.rt.worker.stop()
    w = Work(dg)
    w.make({"op": "group", "by": ["name"], "totals": [{"column": "times", "how": "count"}]}, table=CUS, name="Buyer names")
    w.make({"op": "group", "by": ["due"], "totals": [{"column": "times", "how": "count"}]}, name="Due days")
    types = {t["name"]: t["id"] for t in w.call("GET", "ontology")["object_types"]}
    viewer = dg.new_user("viewer@example.com")
    w.call("POST", "members", {"email": "viewer@example.com", "role": "viewer"})
    assert "Asha Traders" in json.dumps(w.call("GET", "objects?size=200", client=viewer))
    w.call("PUT", "labels", {"id": None, "name": "Clients", "types": [types["Customer"]], "people": []})
    whole = set(w.call("GET", "labels")["items"][0]["whole"])
    seen = w.call("GET", "objects?size=200", client=viewer)
    assert "Asha Traders" not in json.dumps(seen) and "Customer" in whole and len(whole) == 2
    assert {"Invoice", "Receipt"} <= {o["type"] for o in seen["items"]}, "what only links to them stays"
