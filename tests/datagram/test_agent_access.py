"""Hosted MCP: scoped, expiring tokens for one workspace, over HTTPS."""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from dragdata.datagram import db as T

from .test_actions import Client

ALL_TOOLS, WRITES = 14, {"datagram_propose_change", "datagram_submit_action"}


@pytest.fixture
def w(dg):
    return Client(dg)


def _token(w, *scopes, days=30, status=200, client=None, name="Claude"):
    return w.call("POST", "agent-tokens", {"name": name, "scopes": list(scopes or ("read",)), "expires_in_days": days},
                  status, client)


def _rpc(w, token, method="tools/list", params=None, status=200, headers=None, content=None, **extra):
    """An agent: its own client, no cookies and no browser header."""
    msg = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params or {}, **extra}
    h = {"content-type": "application/json", "accept": "application/json, text/event-stream",
         **({"authorization": f"Bearer {token}"} if token else {}), **(headers or {})}
    r = TestClient(w.dg.app).post("/api/dg/mcp", content=json.dumps(msg) if content is None else content, headers=h)
    assert r.status_code == status, r.text
    return r


def _call(w, token, tool, status=200, **args):
    r = _rpc(w, token, "tools/call", {"name": tool, "arguments": args}, status)
    return r.json()["result"] if status == 200 else r


def test_a_read_token_reads_its_workspace_and_only_that(w):
    t = _token(w)["token"]
    init = _rpc(w, t, "initialize", {"protocolVersion": "2025-06-18"}).json()["result"]
    assert init["protocolVersion"] == "2025-06-18"
    names = {x["name"] for x in _rpc(w, t).json()["result"]["tools"]}
    assert len(names) == ALL_TOOLS - 2 and not names & WRITES
    found = _call(w, t, "datagram_search", query="bharat")["structuredContent"]["results"]
    assert [f["id"] for f in found] == [w.ids["C3"]]

    other = Client(w.dg)
    assert _call(w, t, "datagram_get_object", object_id=other.ids["C1"])["isError"]
    assert _call(w, t, "datagram_search", query="a", workspace=other.ws)["isError"]


def test_a_read_token_cannot_propose(w):
    t = _token(w)["token"]
    r = _call(w, t, "datagram_propose_change", 403, title="x", change="set_property", rationale="y")
    assert 'error="insufficient_scope"' in r.headers["www-authenticate"]
    assert not [i for i in w.get("reviews")["items"] if i["kind"] == "agent_proposal"]


def test_a_propose_token_submits_and_a_person_applies(w):
    w.call("PUT", "action-types", w.definition())
    t = _token(w, "propose", name="Credit agent")["token"]
    assert len(_rpc(w, t).json()["result"]["tools"]) == ALL_TOOLS
    out = _call(w, t, "datagram_submit_action", action="raise_limit", object_id=w.ids["C1"], rationale="Pays on time",
                parameters={"limit": 9000, "reason": "growth"})["structuredContent"]
    assert w.props("C1")["creditLimit"] == 5000  # nothing changed yet
    with w.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(T.action_runs.c.submitted_by).where(
            T.action_runs.c.id == out["run_id"])).scalar() == "agent:Credit agent"
    w.call("POST", f"reviews/{out['review_task_id']}/resolve", {"decision": "approve"})
    assert w.props("C1")["creditLimit"] == 9000


def test_missing_wrong_expired_and_revoked_tokens_are_refused(w):
    made = _token(w)
    assert _rpc(w, None, status=401).headers["www-authenticate"].startswith("Bearer")
    for bad in ("dgat_nope", made["token"] + "x", "ünïcode".encode().decode("latin-1")):
        assert 'error="invalid_token"' in _rpc(w, None, status=401, headers={"authorization": f"Bearer {bad}".encode(
            "latin-1")}).headers["www-authenticate"]
    _rpc(w, made["token"])
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.agent_tokens.update().values(expires_at=T.now() - timedelta(seconds=1)))
    _rpc(w, made["token"], status=401)
    assert w.get("agent-tokens")["items"][0]["status"] == "expired"

    second = _token(w)
    w.call("DELETE", f"agent-tokens/{second['id']}")
    _rpc(w, second["token"], status=401)
    w.call("DELETE", f"agent-tokens/{second['id']}", status=404)


def test_a_token_dies_with_its_makers_ownership(w):
    boss = w.member("boss@example.com", "owner")
    t = _token(w, client=boss)["token"]
    _rpc(w, t)
    w.call("POST", "members", {"email": "boss@example.com", "role": "editor"})
    _rpc(w, t, status=401)
    w.call("POST", "members", {"email": "boss@example.com", "role": "owner"})
    _rpc(w, t)
    with w.dg.rt.engine.begin() as conn:
        conn.execute(T.users.update().where(T.users.c.email == "boss@example.com").values(is_active=False))
    _rpc(w, t, status=401)


def test_only_owners_manage_tokens(w):
    editor, stranger = w.member("ed@example.com", "editor"), w.dg.new_user("out@example.com")
    made = _token(w)
    _token(w, status=403, client=editor)
    _token(w, status=404, client=stranger)
    w.call("DELETE", f"agent-tokens/{made['id']}", status=403, client=editor)
    assert editor.get(f"/api/dg/workspaces/{w.ws}/agent-tokens").status_code == 403
    other = Client(w.dg)
    other.call("DELETE", f"agent-tokens/{made['id']}", status=404)  # another workspace's token
    _rpc(w, made["token"])


def test_the_token_is_shown_once_and_stored_as_a_digest(w):
    made = _token(w, "propose")
    _rpc(w, made["token"])
    listed = w.get("agent-tokens")
    assert made["token"] not in json.dumps(listed) and "token_hash" not in json.dumps(listed)
    item = listed["items"][0]
    assert (item["scopes"], item["calls"], item["status"]) == (["propose", "read"], 1, "active")
    assert item["last_used_at"] and made["token"].endswith(item["hint"])
    with w.dg.rt.engine.connect() as conn:
        assert made["token"] not in str(conn.execute(sa.select(T.agent_tokens)).all())
        assert made["token"] not in str(conn.execute(sa.select(T.audit_events)).all())


def test_expiry_is_bounded(w):
    for days in (0, 366):
        _token(w, days=days, status=422)
    w.call("POST", "agent-tokens", {"name": "x", "scopes": ["admin"]}, 422)


def test_transport_rules(w):
    t = _token(w)["token"]
    c, auth = TestClient(w.dg.app), {"authorization": f"Bearer {t}"}
    assert c.get("/api/dg/mcp", headers=auth).status_code == 405
    assert c.delete("/api/dg/mcp", headers=auth).status_code == 405
    note = _rpc(w, t, status=202, content=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    assert note.content == b""
    _rpc(w, t, headers={"mcp-protocol-version": "2025-11-25"})
    _rpc(w, t, status=400, headers={"mcp-protocol-version": "1999-01-01"})
    _rpc(w, t, status=403, headers={"origin": "https://evil.example"})
    _rpc(w, t, status=403, headers={"origin": "null"})
    _rpc(w, t, headers={"origin": "http://testserver"})
    _rpc(w, t, status=415, headers={"content-type": "text/plain"})
    _rpc(w, t, status=413, content="x" * (256 * 1024 + 1))
    for bad in ("{", "[]", '"a"', "[" * 200_000, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": []})):
        _rpc(w, t, status=400, content=bad)
    assert _rpc(w, t, "nope").json()["error"]["code"] == -32601


def test_a_browser_session_is_not_an_agent_token(w):
    r = w.c.post("/api/dg/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401
    t = _token(w)["token"]
    r = TestClient(w.dg.app).get(f"/api/dg/workspaces/{w.ws}/objects", headers={"authorization": f"Bearer {t}"})
    assert r.status_code == 401  # and an agent token does not open the web API


def test_declared_limits_are_enforced(w):
    t = _token(w)["token"]
    for args in ({"query": "a", "limit": 100000}, {"query": "a", "limit": "20"}, {"query": "a", "limit": True},
                 {"query": ["a"]}, {"query": "a" * 201}):
        assert _call(w, t, "datagram_search", **args)["isError"], args
    assert _rpc(w, t, "tools/call", {"name": ["x"]}).json()["result"]["isError"]
    assert _rpc(w, t, "tools/call", {"name": "datagram_search", "arguments": ["x"]}).json()["result"]["isError"]


def _modern(w, token, method="tools/list", status=200, headers=None, version="2026-07-28", meta=None, **params):
    if meta is None:
        meta = {"io.modelcontextprotocol/protocolVersion": version, "io.modelcontextprotocol/clientCapabilities": {}}
    sent = {"mcp-protocol-version": version, "mcp-method": method,
            **({"mcp-name": params["name"]} if "name" in params else {}), **(headers or {})}
    return _rpc(w, token, method, {**params, "_meta": meta}, status, sent).json()


def test_the_newest_protocol_works_without_a_handshake(w):
    t = _token(w)["token"]
    found = _modern(w, t, "server/discover")["result"]
    assert found["supportedVersions"][0] == "2026-07-28" and found["resultType"] == "complete"
    listed = _modern(w, t)["result"]
    assert len(listed["tools"]) == ALL_TOOLS - 2 and listed["cacheScope"] == "private" and listed["ttlMs"] >= 0
    hit = _modern(w, t, "tools/call", name="datagram_search", arguments={"query": "bharat"})["result"]
    assert hit["resultType"] == "complete" and hit["structuredContent"]["results"][0]["id"] == w.ids["C3"]
    _modern(w, t, "tools/call", 403, name="datagram_propose_change", arguments={})


def test_the_newest_protocol_rejects_what_it_must(w):
    t = _token(w)["token"]
    code = {"mismatch": -32020, "version": -32022, "params": -32602, "method": -32601}
    call = {"name": "datagram_ontology", "arguments": {}}
    for bad in ({"mcp-method": "tools/call"}, {"mcp-protocol-version": "2025-11-25"}):
        assert _modern(w, t, status=400, headers=bad)["error"]["code"] == code["mismatch"]
    assert _modern(w, t, "tools/call", 400, {"mcp-name": "datagram_search"}, **call)["error"]["code"] == code["mismatch"]
    old = _modern(w, t, status=400, version="1900-01-01")["error"]
    assert old["code"] == code["version"] and old["data"]["requested"] == "1900-01-01"
    assert _modern(w, t, status=400, meta={"io.modelcontextprotocol/protocolVersion": "2026-07-28"})["error"]["code"] == code["params"]
    assert _modern(w, t, status=400, meta={})["error"]["code"] == code["params"]
    assert _modern(w, t, "server/discover", 400, meta=[])["error"]["code"] == code["params"]
    for gone in ("ping", "initialize", "nope"):
        assert _modern(w, t, gone, 404)["error"]["code"] == code["method"]
