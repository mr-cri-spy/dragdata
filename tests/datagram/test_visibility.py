"""Properties limited to a role: every way of reading data is tried, by people and by agents."""
from __future__ import annotations

import itertools
import json
import re

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram import sources as S
from dragdata.datagram.mcp_server import TOOLS, DataGramMCP
from dragdata.datagram.pipeline import type_id_for
from dragdata.datagram.visibility import CLEARED

from .conftest import H
from .test_actions import Client

FIRST = (b"customer_id,name,city,phone,credit_limit\nC1,Asha Traders,Pune,5550184321,48213\n"
         b"C2,Asha Trader,Pune,5550184321,48213\nC3,Bharat Foods,Delhi,5550177777,100\n")
SECOND = b"customer_id,name,city,phone,credit_limit\nC1,Asha Traders,Pune,5550199999,48213\n"
ORDERS = b"order_id,customer_id,customer_phone,amount\nO1,C1,5550184321,10\nO2,C3,5550177777,20\n"
# Letters may not touch the number, because a random ID can spell one: "ver_2da0b80482994b" is not 48299.
SECRET = re.compile(r"(?<![0-9a-f])(?:55501|48213|48299)\d*(?![0-9a-f])")


class Seeded(Client):
    def __init__(self, dg, visible_to="editor"):
        self.dg, self.c, self.ws = dg, dg.client, dg.workspace()
        for name, data in (("customers.csv", FIRST), ("update.csv", SECOND), ("orders.csv", ORDERS)):
            dg.upload(self.ws, [(name, data)])
        self.source = self.call("POST", "sources", {"name": "Orders", "config": {
            "kind": "web", "url": "https://files.example.com/orders.csv"}})["id"]
        S.pull_one(dg.rt.engine, dg.rt.store, dg.settings, lambda *_: (ORDERS, "csv"))
        dg.drain()
        items = [o for o in self.get("objects?size=50")["items"] if o["type"] == "Customer"]
        self.ids = {o["key"].upper(): o["id"] for o in items}
        self.type_id = items[0]["type_id"]
        self.call("PUT", "action-types", self.definition(
            parameters=[{"name": "limit", "type": "number"}], checks=[],
            edits=[{"op": "set_property", "property": "creditLimit", "parameter": "limit"}]))
        self.call("POST", "action-types/raise_limit/runs", {"object_id": self.ids["C1"], "parameters": {"limit": 48299}})
        self.call("POST", f"objects/{self.ids['C3']}/properties", {"property": "phone", "value": "5550155555"})
        self.call("PUT", "measures", {"kind": "metric", "name": "top_limit", "title": "Highest credit limit",
                                      "object_type_id": self.type_id, "aggregate": "max", "property": "creditLimit"})
        self.board = self.call("POST", "dashboards", {"name": "Limits", "filters": ["phone"], "tiles": [
            {"kind": "number", "measure": "top_limit"},
            {"kind": "list", "object_type_id": self.type_id, "columns": ["phone", "creditLimit"], "sort": "creditLimit"}]})["id"]
        for prop in ("phone", "creditLimit"):
            self.limit(prop, visible_to)

    def limit(self, prop, visible_to, status=200, client=None, type_id=None):
        return self.call("PUT", f"ontology/types/{type_id or self.type_id}/visibility",
                         {"property": prop, "visible_to": visible_to}, status, client)

    def everything(self, client):
        """GET every workspace route with every real id. Returns {url: (status, text)}."""
        ids = {"fid": [f["id"] for f in self.get("files")["items"]],
               "did": [d["id"] for d in self.get("datasets")["items"]],
               "tid": [t["id"] for t in self.get("ontology")["object_types"]],
               "lid": [lt["id"] for lt in self.get("ontology")["link_types"]],
               "oid": [o["id"] for o in self.get("objects?size=200")["items"]], "name": ["top_limit"], "sid": [self.source], "board": [self.board],
               "rid": [r["id"] for d in self.get("datasets")["items"] for r in self.get(f"datasets/{d['id']}/rows?size=100")["items"]],
               "case_id": [c["id"] for c in self.get("cashflow/exceptions")["items"]],
               "aid": ["at_none"], "pid": ["wpg_none"], "language": ["python", "typescript"],
               "package": ["lbp_none"], "number": ["1.0.0"]}
        out = {}
        for path, methods in self.dg.app.openapi()["paths"].items():
            if "get" not in methods or "{ws}" not in path or path.endswith("/stream"):
                continue
            names = [n for n in ids if f"{{{n}}}" in path]
            for combo in itertools.product(*(ids[n] for n in names)):
                url = path.format(ws=self.ws, **dict(zip(names, combo)))
                if path.endswith("/path"):
                    url += f"?source={self.ids['C1']}&target={self.ids['C3']}"
                if path.endswith("/linked"):
                    url = url.replace("top_limit", "raise_limit") + f"?object_id={self.ids['C1']}"
                if path.endswith("/tds/letter"):
                    url += "?customer=asha&year=2025-26"
                if path.endswith("/search"):
                    url += "?q=asha"
                if path.endswith("/ontology/export"):
                    url += "?instances=true"
                if path.endswith("/reviews"):
                    url += "?status=all"
                r = client.get(url)
                out[url] = (r.status_code, r.text)
        return out


@pytest.fixture
def s(dg):
    return Seeded(dg)


def _leaks(seen):
    # The microseconds of a timestamp can happen to spell one of the short numbers.
    seen = {url: (status, re.sub(r'("(?:\w+_at|as_of)":")\d{4}-\d\d-\d\dT[\d:.]+', r"\1", text)) for url, (status, text) in seen.items()}
    return sorted(url.split(f"/{'ws_'}")[-1].split("/", 1)[-1] for url, (_, text) in seen.items()
                  if SECRET.search(text))


def test_no_route_shows_a_hidden_value(s):
    s.call("POST", "cashflow/demo/load")
    viewer = s.member("viewer@example.com", "viewer")
    owner_sees = _leaks(s.everything(s.c))
    # The attempt means something only if the values are there to be found.
    assert {u.split("/")[0].split("?")[0] for u in owner_sees} >= {"objects", "datasets", "reviews", "search", "action-runs", "sources",
                                                                  "measures", "graph", "ontology", "dashboards"}
    seen = s.everything(viewer)
    assert _leaks(seen) == []
    # Nothing is attached here, so that route finds nothing. test_attached looks at a file in a hidden property.
    assert {status for u, (status, _) in seen.items() if "/at_none" not in u} == {200, 403}
    closed = {u.split(s.ws + "/")[1].split("?")[0] for u, (status, _) in seen.items() if status == 403}
    assert {"graph/export", "ontology/export"} <= closed and "objects" not in closed


def test_a_route_nobody_cleared_is_closed(s):
    paths = {(m.upper(), p) for p, ms in s.dg.app.openapi()["paths"].items() for m in ms}
    assert CLEARED <= paths  # no stale entries that a later route could inherit
    viewer = s.member("viewer@example.com", "viewer")
    assert "hidden" in s.call("GET", "graph/export", status=403, client=viewer)["detail"]
    s.limit("phone", "viewer")
    s.limit("creditLimit", "viewer")
    assert viewer.get(f"/api/dg/workspaces/{s.ws}/graph/export").status_code == 200


def test_searching_for_a_hidden_value_finds_nothing(s):
    viewer = s.member("viewer@example.com", "viewer")
    did = next(d["id"] for d in s.get("datasets")["items"] if d["name"].startswith("customers"))
    for path, count in (("search?q=5550184321", lambda d: len(d["objects"]) + len(d["records"])),
                        ("objects?q=5550184321", lambda d: d["total"]),
                        (f"datasets/{did}/rows?q=5550184321", lambda d: d["total"]),
                        (f"datasets/{did}/rows?filter_column=phone&filter_value=5550184321", lambda d: d["total"])):
        assert count(s.get(path)) > 0 and count(s.get(path, viewer)) == 0, path
    assert s.get("objects?q=asha", viewer)["total"] == 2
    asked = s.call("POST", "ask", {"question": "highest credit limit"}, client=viewer)
    assert "hidden from your role" in asked["answer"] and "48" not in asked["answer"]


def test_the_object_page_says_something_is_hidden(s):
    viewer = s.member("viewer@example.com", "viewer")
    d = s.get(f"objects/{s.ids['C1']}", viewer)
    assert d["object"]["hidden_properties"] == ["creditLimit", "phone"] and d["object"]["properties"]["city"] == "Pune"
    assert s.obj("C1")["object"]["hidden_properties"] == []
    types = {t["id"]: t for t in s.get("ontology")["object_types"]}
    assert {p["name"]: p["visible_to"] for p in types[s.type_id]["properties"]}["phone"] == "editor"


def test_an_editor_cannot_write_or_unhide_what_only_owners_see(dg):
    s = Seeded(dg, "owner")
    ed = s.member("ed@example.com", "editor")
    assert _leaks(s.everything(ed)) == []
    s.call("POST", f"objects/{s.ids['C1']}/properties", {"property": "phone", "value": "1"}, 403, ed)
    s.call("POST", f"objects/{s.ids['C1']}/properties", {"property": "city", "value": "Goa"}, 200, ed)
    s.call("POST", "action-types/raise_limit/runs", {"object_id": s.ids["C1"], "parameters": {"limit": 1}}, 403, ed)
    run = next(r["id"] for r in s.get("action-runs")["items"] if r["parameters"].get("property") == "phone")
    s.call("POST", f"action-runs/{run}/undo", {}, 403, ed)
    assert s.props("C3")["phone"] == "5550155555"  # the refused undo changed nothing
    conflict = next(r["id"] for r in s.get("reviews?status=all")["items"] if r["payload"].get("property") == "phone")
    s.call("POST", f"reviews/{conflict}/resolve", {"decision": "reject"}, 403, ed)
    s.call("PUT", "measures", {"kind": "rule", "name": "probe", "title": "Probe the limit", "object_type_id": s.type_id,
                               "conditions": [{"property": "creditLimit", "op": "gt", "value": 5}]}, 403, ed)
    s.limit("phone", "viewer", 403, ed)
    mapping = next(m["id"] for m in s.get("ontology")["mappings"] if m["source_column"] == "phone")
    r = ed.patch(f"/api/dg/workspaces/{s.ws}/ontology/mappings/{mapping}", json={"property_name": "open"}, headers=H)
    assert r.status_code == 403


def test_a_renamed_property_stays_hidden(s):
    viewer = s.member("viewer@example.com", "viewer")
    for m in s.get("ontology")["mappings"]:
        if m["source_column"] in ("phone", "customer_phone"):
            r = s.c.patch(f"/api/dg/workspaces/{s.ws}/ontology/mappings/{m['id']}", json={"property_name": "mobile"}, headers=H)
            assert r.status_code == 200, r.text
    assert "mobile" in json.dumps(s.obj("C1")["object"]["properties"])
    assert _leaks(s.everything(viewer)) == []
    s.dg.upload(s.ws, [("later.csv", SECOND.replace(b"99999", b"12345"))])  # and in files that arrive later
    assert _leaks(s.everything(viewer)) == []


def test_agents_see_what_a_viewer_sees(s):
    server = DataGramMCP(s.dg.rt.engine, s.ws, s.dg.settings, actor="agent-7")

    def call(tool, **args):
        out = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})
        return out["result"]
    c1 = s.ids["C1"]
    args = {"datagram_search": {"query": "asha"}, "datagram_get_object": {"object_id": c1}, "datagram_lineage": {"object_id": c1},
            "datagram_neighbors": {"object_id": c1}, "datagram_path": {"source_id": c1, "target_id": s.ids["C3"]},
            "datagram_ask": {"question": "highest credit limit"}, "datagram_measures": {"name": "top_limit"},
            "datagram_reviews": {"status": "all"}, "datagram_ontology": {}, "datagram_export_ontology": {"format": "okf"},
            "datagram_actions": {}, "datagram_usage": {"type": "Customer"}, "datagram_sql": {"query": "SELECT * FROM Customer"}, "datagram_function": {}}
    assert args.keys() == {t["name"] for t in TOOLS if t["annotations"]["readOnlyHint"]}
    for tool, a in args.items():
        out = call(tool, **a)
        assert not out.get("isError"), out
        assert not SECRET.search(json.dumps(out)), tool
    assert call("datagram_search", query="5550184321")["structuredContent"]["results"] == []
    probe = call("datagram_propose_change", title="Set the phone", change="set_property", object_id=c1, property="phone",
                 value="1", rationale="The source says so")
    assert probe["isError"] and "hidden" in json.dumps(probe)
    assert call("datagram_submit_action", action="raise_limit", object_id=c1, parameters={"limit": 5},
                rationale="The source says so")["isError"]


def test_a_webhook_names_the_change_but_not_the_value(s):
    with s.dg.rt.engine.begin() as conn:
        conn.execute(T.webhooks.insert().values(id="wh_1", workspace_id=s.ws, name="ERP", url="https://example.com/x",
                                                events=["action.applied"], ciphertext="x", active=True,
                                                created_by="u", created_at=T.now()))
    s.call("POST", f"objects/{s.ids['C1']}/properties", {"property": "phone", "value": "5550100000"})
    s.call("POST", f"objects/{s.ids['C1']}/properties", {"property": "city", "value": "Goa"})
    with s.dg.rt.engine.connect() as conn:
        sent = [p["data"]["changes"][0] for p in conn.execute(sa.select(T.webhook_deliveries.c.payload).order_by(
            T.webhook_deliveries.c.created_at)).scalars()]
    assert sent[0] == {"op": "set_property", "property": "phone", "hidden": True}
    assert sent[1]["value"] == "Goa"


def test_names_and_keys_cannot_be_hidden(s):
    for prop in ("name", "customer_id", "customerId"):
        r = s.c.put(f"/api/dg/workspaces/{s.ws}/ontology/types/{s.type_id}/visibility",
                    json={"property": prop, "visible_to": "owner"}, headers=H)
        assert r.status_code in (404, 422), r.text
    s.limit("nope", "owner", 404)
    r = s.c.patch(f"/api/dg/workspaces/{s.ws}/ontology/types/{s.type_id}", json={"title_property": "phone"}, headers=H)
    assert r.status_code == 422


def test_a_title_taken_from_a_hidden_value_is_replaced(dg):
    w = Client(dg)
    r = w.c.patch(f"/api/dg/workspaces/{w.ws}/ontology/types/{w.type_id}", json={"title_property": "city"}, headers=H)
    assert r.status_code == 200
    with dg.rt.engine.begin() as conn:  # a type that never had a name column
        conn.execute(T.object_types.update().where(T.object_types.c.id == w.type_id).values(title_property=None))
    w.call("PUT", f"ontology/types/{w.type_id}/visibility", {"property": "city", "visible_to": "owner"})
    assert w.obj("C1")["object"]["title"] == "c1"


def test_cashflow_pages_close_only_when_their_own_properties_are_hidden(s):
    viewer = s.member("viewer@example.com", "viewer")
    s.call("POST", "cashflow/demo/load", {})
    assert viewer.get(f"/api/dg/workspaces/{s.ws}/cashflow/summary").status_code == 200
    s.limit("amount", "owner", type_id=type_id_for(s.ws, "sales_invoice"))
    assert viewer.get(f"/api/dg/workspaces/{s.ws}/cashflow/summary").status_code == 403
