"""DataGram MCP server: protocol handshake, read tools, workspace scoping and propose-only writes."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest
import sqlalchemy as sa

from dragdata.datagram import db as T
from dragdata.datagram.mcp_server import TOOLS, DataGramMCP, serve


def _ws(dg) -> str:
    ws = dg.workspace()
    dg.upload(ws, dg.examples("banking"))
    return ws


def _call(server, name, **args) -> tuple[dict, bool]:
    resp = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": name, "arguments": args}})
    res = resp["result"]
    return json.loads(res["content"][0]["text"]), res["isError"]


def test_initialize_and_list_tools(dg):
    server = DataGramMCP(dg.rt.engine, _ws(dg), dg.settings)
    init = server.handle({"jsonrpc": "2.0", "id": 0, "method": "initialize",
                          "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                     "clientInfo": {"name": "test", "version": "1"}}})["result"]
    assert init["protocolVersion"] == "2025-06-18"
    assert "tools" in init["capabilities"] and init["serverInfo"]["name"] == "datagram"
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    assert {t["name"] for t in tools} == {t["name"] for t in TOOLS}
    # Only the two that ask a person to approve something are not read-only.
    assert [t["name"] for t in tools if not t["annotations"]["readOnlyHint"]] == [
        "datagram_propose_change", "datagram_submit_action"]
    assert server.handle({"jsonrpc": "2.0", "id": 3, "method": "nope"})["error"]["code"] == -32601


def test_read_tools_answer_with_sources(dg):
    server = DataGramMCP(dg.rt.engine, _ws(dg), dg.settings)
    onto, err = _call(server, "datagram_ontology")
    assert not err and {"Account", "Transaction", "Product"} <= {t["name"] for t in onto["object_types"]}
    found, _ = _call(server, "datagram_search", query="1001", type="Account")
    acct = found["results"][0]
    assert acct["key"] == "1001"
    detail, _ = _call(server, "datagram_get_object", object_id=acct["id"])
    assert {f["filename"] for f in detail["source_files"]} >= {"accounts.csv"}
    lineage, _ = _call(server, "datagram_lineage", object_id=acct["id"])
    assert lineage["chains"] and all(c["file"] for c in lineage["chains"] if c["record"])
    product = _call(server, "datagram_search", query="abc", type="Product")[0]["results"][0]
    path, _ = _call(server, "datagram_path", source_id=acct["id"], target_id=product["id"])
    assert path["found"] and [n["type"] for n in path["nodes"]] == ["Account", "Transaction", "Product"]
    near, _ = _call(server, "datagram_neighbors", object_id=acct["id"], depth=1)
    assert len(near["nodes"]) > 1
    ttl, _ = _call(server, "datagram_export_ontology", format="turtle")
    assert "owl:Class" in ttl["turtle"]
    okf, _ = _call(server, "datagram_export_ontology", format="okf")
    assert "index.md" in okf["files"]


def test_tools_cannot_reach_another_workspace(dg):
    ws_a = _ws(dg)
    ws_b = dg.workspace("Other")
    dg.upload(ws_b, dg.examples("banking"))
    server = DataGramMCP(dg.rt.engine, ws_a, dg.settings)
    with dg.rt.engine.connect() as conn:
        foreign = conn.execute(sa.select(T.objects.c.id).where(T.objects.c.workspace_id == ws_b)).scalar()
    for tool, args in (("datagram_get_object", {"object_id": foreign}),
                       ("datagram_lineage", {"object_id": foreign}),
                       ("datagram_neighbors", {"object_id": foreign}),
                       ("datagram_propose_change", {"title": "x" * 5, "change": "other", "rationale": "y" * 12,
                                                    "object_id": foreign})):
        data, err = _call(server, tool, **args)
        assert err and "not found" in data["error"], tool
    data, err = _call(server, "datagram_search", query="1001")
    assert {r["id"] for r in data["results"]}.isdisjoint({foreign})


def test_proposal_only_opens_a_review_task(dg):
    ws = _ws(dg)
    server = DataGramMCP(dg.rt.engine, ws, dg.settings, actor="claude-test")
    acct = _call(server, "datagram_search", query="1001", type="Account")[0]["results"][0]
    before = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{acct['id']}").json()["object"]["properties"]
    args = {"title": "Correct the account holder's city", "change": "set_property", "object_id": acct["id"],
            "property": "city", "value": "Hyderabad", "rationale": "The scanned statement on page 2 shows a new city."}
    first, err = _call(server, "datagram_propose_change", **args)
    assert not err and first["created"] and first["status"] == "open"
    again, _ = _call(server, "datagram_propose_change", **args)
    assert again["created"] is False and again["review_task_id"] == first["review_task_id"]  # idempotent
    after = dg.client.get(f"/api/dg/workspaces/{ws}/objects/{acct['id']}").json()["object"]["properties"]
    assert after == before  # nothing applied
    reviews = dg.client.get(f"/api/dg/workspaces/{ws}/reviews").json()["items"]
    task = next(r for r in reviews if r["id"] == first["review_task_id"])
    assert task["kind"] == "agent_proposal" and task["payload"]["proposed_by"] == "claude-test"
    assert dg.count(T.audit_events, action="mcp.proposal_created") == 1
    # A person can still decide through the normal review endpoint.
    r = dg.client.post(f"/api/dg/workspaces/{ws}/reviews/{task['id']}/resolve", json={"decision": "reject"},
                       headers={"x-datagram-client": "web"})
    assert r.status_code == 200, r.text


def test_bad_arguments_are_tool_errors(dg):
    server = DataGramMCP(dg.rt.engine, _ws(dg), dg.settings)
    data, err = _call(server, "datagram_search")
    assert err and "Missing" in data["error"]
    data, err = _call(server, "datagram_search", query="x", workspace="ws_other")
    assert err and "Unknown arguments" in data["error"]
    data, err = _call(server, "datagram_search", query="x", type="Nope")
    assert err and "Unknown object type" in data["error"]


def test_stdio_loop(dg):
    server = DataGramMCP(dg.rt.engine, _ws(dg), dg.settings)
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}),
             json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
             "not json",
             json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                         "params": {"name": "datagram_ontology", "arguments": {}}})]
    out = io.StringIO()
    serve(server, io.StringIO("\n".join(lines) + "\n"), out)
    replies = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [1, None, 2]
    assert replies[0]["result"]["protocolVersion"] == "2025-11-25"  # unknown version -> our latest
    assert replies[1]["error"]["code"] == -32700
    assert replies[2]["result"]["structuredContent"]["object_types"]


@pytest.mark.skipif(os.environ.get("DATAGRAM_TEST_DATABASE_URL", "").startswith("postgres"),
                    reason="subprocess check uses the SQLite file")
def test_module_runs_as_a_process(dg):
    ws = _ws(dg)
    env = {**os.environ, "DATABASE_URL": dg.settings.database_url, "DATAGRAM_ENABLED": "true"}
    msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]
    proc = subprocess.run([sys.executable, "-m", "dragdata.datagram.mcp_server", "--workspace", ws],
                          input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True,
                          env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    replies = [json.loads(x) for x in proc.stdout.splitlines()]
    assert replies[1]["result"]["tools"]


def test_missing_database_gives_a_one_line_error(tmp_path):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path / 'empty.db'}"}
    run = subprocess.run([sys.executable, "-m", "dragdata.datagram.mcp_server", "--workspace", "ws_x"],
                         input="", capture_output=True, text=True, env=env, timeout=60)
    assert run.returncode == 1
    assert "set DATABASE_URL" in run.stderr and "Traceback" not in run.stderr
