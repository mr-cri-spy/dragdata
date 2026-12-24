"""Pip: guide mode without a key, encrypted bring-your-own key, and the privacy boundary."""
from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

H = {"x-datagram-client": "web"}
KEY = "sk-ant-test-" + "x" * 30 + "WXYZ"


def test_guide_mode_without_any_key(dg):
    ws = dg.workspace()
    st = dg.client.get("/api/dg/assistant/status", params={"workspace_id": ws}).json()
    assert st["mode"] == "guide" and st["source"] == "none"
    assert st["tips"][0]["action"]["to"] == "uploads"
    r = dg.client.post("/api/dg/assistant/chat", headers=H, json={
        "workspace_id": ws, "messages": [{"role": "user", "content": "what is this?"}]}).json()
    assert r["mode"] == "guide" and r["reply"]


def test_guide_tips_follow_workspace_state(dg):
    ws = dg.workspace()
    dg.upload(ws, dg.examples("batch1"))
    dg.upload(ws, dg.examples("batch2"))
    tips = dg.client.get("/api/dg/assistant/status", params={"workspace_id": ws}).json()["tips"]
    joined = " ".join(t["text"] for t in tips)
    assert "duplicate" in joined and "conflict" in joined and "Customer" in joined


def test_workspace_key_is_encrypted_owner_only_and_never_returned(dg):
    ws = dg.workspace()
    r = dg.client.put(f"/api/dg/workspaces/{ws}/assistant/key", headers=H, json={"api_key": KEY})
    assert r.status_code == 200
    body = r.text
    assert KEY not in body and "x" * 30 not in body
    assert r.json()["workspace_key"] == {"set": True, "readable": True, "ends_with": "WXYZ",
                                         "set_at": r.json()["workspace_key"]["set_at"]}
    assert r.json()["mode"] == "claude" and r.json()["source"] == "workspace"
    from dragdata.datagram import db as T
    with dg.rt.engine.connect() as conn:
        stored = conn.execute(T.workspace_secrets.select()).mappings().one()
    assert KEY not in stored["ciphertext"]
    editor = dg.new_user("ed@example.com")
    dg.client.post(f"/api/dg/workspaces/{ws}/members", headers=H, json={"email": "ed@example.com", "role": "editor"})
    assert editor.put(f"/api/dg/workspaces/{ws}/assistant/key", headers=H, json={"api_key": KEY}).status_code == 403
    assert editor.delete(f"/api/dg/workspaces/{ws}/assistant/key", headers=H).status_code == 403
    outsider = dg.new_user("out@example.com")
    assert outsider.get("/api/dg/assistant/status", params={"workspace_id": ws}).status_code == 404
    assert dg.client.put(f"/api/dg/workspaces/{ws}/assistant/key", headers=H,
                         json={"api_key": "not-a-key-example"}).status_code == 422
    r = dg.client.delete(f"/api/dg/workspaces/{ws}/assistant/key", headers=H).json()
    assert r["mode"] == "guide"


def test_claude_call_sends_no_workspace_data_unless_shared(dg, monkeypatch):
    from dragdata.datagram import assistant as A
    calls = []

    class FakeMessages:
        def create(self, **kw):
            calls.append(kw)
            return SimpleNamespace(stop_reason="end_turn", model=kw["model"],
                                   content=[SimpleNamespace(type="text", text="Hello from Pip")])

    monkeypatch.setattr(A, "_client", lambda key: SimpleNamespace(beta=SimpleNamespace(messages=FakeMessages())))
    ws = dg.workspace()
    dg.upload(ws, dg.examples("batch1"))
    dg.client.put(f"/api/dg/workspaces/{ws}/assistant/key", headers=H, json={"api_key": KEY})
    msg = {"workspace_id": ws, "page": "graph", "messages": [{"role": "user", "content": "what should I look at?"}]}
    r = dg.client.post("/api/dg/assistant/chat", headers=H, json=msg).json()
    assert r["mode"] == "claude" and r["reply"] == "Hello from Pip" and r["shared"] == ["page"]
    system_text = calls[0]["system"][1]["text"]
    assert "Customer" not in system_text and "C004" not in system_text and "Acme" not in system_text
    assert calls[0]["model"] == "claude-opus-5-5" and calls[0]["fallbacks"] == "default"
    r = dg.client.post("/api/dg/assistant/chat", headers=H, json={**msg, "share_summary": True}).json()
    system_text = calls[1]["system"][1]["text"]
    assert "Customer" in system_text and "workspace_summary" in r["shared"]
    # Row values and document text never leave, even when the summary is shared.
    assert "Acme" not in system_text and "C004" not in system_text and "Bluefin" not in system_text
    audit = dg.client.get(f"/api/dg/workspaces/{ws}/audit").json()["items"]
    assert any(a["action"] == "assistant.claude_call" for a in audit)


def test_sample_packs_download(dg):
    assert [p["id"] for p in dg.client.get("/api/dg/samples").json()["items"]] == ["batch1", "batch2", "banking"]
    r = dg.client.get("/api/dg/samples/batch1.zip")
    assert r.status_code == 200 and r.content[:2] == b"PK"
    assert TestClient(dg.app).get("/api/dg/samples/batch1.zip").status_code == 401


def test_claude_error_falls_back_to_guide_mode_with_reason(dg, monkeypatch):
    import anthropic
    import httpx

    from dragdata.datagram import assistant as A
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")

    def bad(**kw):
        body = {"type": "error", "error": {"type": "invalid_request_error",
                                           "message": "Your credit balance is too low."}}
        raise anthropic.BadRequestError("bad", response=httpx.Response(400, request=req, json=body), body=body)

    plain_calls = []

    def plain(**kw):
        plain_calls.append(kw)
        bad(**kw)

    fake = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=bad)),
                           messages=SimpleNamespace(create=plain))
    monkeypatch.setattr(A, "_client", lambda key: fake)
    ws = dg.workspace()
    dg.client.put(f"/api/dg/workspaces/{ws}/assistant/key", headers=H, json={"api_key": KEY})
    r = dg.client.post("/api/dg/assistant/chat", headers=H, json={
        "workspace_id": ws, "page": "uploads", "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    body = r.json()
    # Retried once without the fallback beta, then answered in guide mode with the API's reason.
    assert len(plain_calls) == 1 and "fallbacks" not in plain_calls[0]
    assert body["mode"] == "guide" and "credit balance is too low" in body["notice"]
    assert KEY not in r.text


def test_every_tip_leads_to_a_page_that_exists():
    from pathlib import Path

    from dragdata.datagram.assistant import guide_tips

    app = (Path(__file__).parents[2] / "frontend/src/App.tsx").read_text()
    busy = {"files": 3, "processing": 1, "failed_files": 1, "files_needing_review": 1, "open_duplicate_reviews": 1,
            "open_conflict_reviews": 1, "object_types": [{"name": "Invoice", "objects": 2}]}
    quiet = {k: 0 for k in busy} | {"files": 3, "object_types": busy["object_types"]}
    tips = guide_tips({"files": 0}) + guide_tips(busy) + guide_tips(quiet)
    to = {t["action"]["to"] for t in tips if t["action"]}
    assert to == {"uploads", "reviews", "graph", "search"} and all(f'"/w/:ws/{p}"' in app for p in to)
