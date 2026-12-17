"""Authentication, authorization and cross-tenant isolation."""
from __future__ import annotations

from fastapi.testclient import TestClient

H = {"x-datagram-client": "web"}


def _victim(dg):
    ws = dg.workspace("Victim")
    items = dg.upload(ws, dg.examples("batch1"))
    objs = dg.client.get(f"/api/dg/workspaces/{ws}/objects", params={"size": 5}).json()["items"]
    ds = dg.client.get(f"/api/dg/workspaces/{ws}/datasets").json()["items"][0]
    return ws, items[0]["file_id"], objs[0]["id"], ds["id"]


def test_unauthenticated_requests_are_refused(dg):
    anon = TestClient(dg.app)
    for path in ("/api/dg/workspaces", "/api/dg/auth/me", "/api/dg/system/health"):
        assert anon.get(path).status_code == 401


def test_state_changes_need_the_client_header(dg):
    r = dg.client.post("/api/dg/workspaces", json={"name": "x"})
    assert r.status_code == 403
    anon = TestClient(dg.app)
    assert anon.post("/api/dg/auth/login", json={"email": "admin@example.com", "password": "x" * 12}).status_code == 403


def test_cross_tenant_access_is_denied_everywhere(dg):
    ws, fid, oid, did = _victim(dg)
    attacker = dg.new_user("mallory@example.com")
    own = dg.workspace("Mine", client=attacker)
    gets = [f"/api/dg/workspaces/{ws}", f"/api/dg/workspaces/{ws}/overview", f"/api/dg/workspaces/{ws}/files",
            f"/api/dg/workspaces/{ws}/files/{fid}", f"/api/dg/workspaces/{ws}/files/{fid}/download",
            f"/api/dg/workspaces/{ws}/objects", f"/api/dg/workspaces/{ws}/objects/{oid}",
            f"/api/dg/workspaces/{ws}/objects/{oid}/lineage", f"/api/dg/workspaces/{ws}/graph",
            f"/api/dg/workspaces/{ws}/graph/neighbors/{oid}", f"/api/dg/workspaces/{ws}/graph/export",
            f"/api/dg/workspaces/{ws}/datasets/{did}/rows", f"/api/dg/workspaces/{ws}/datasets/{did}/export.csv",
            f"/api/dg/workspaces/{ws}/search?q=acme", f"/api/dg/workspaces/{ws}/events",
            f"/api/dg/workspaces/{ws}/events/stream", f"/api/dg/workspaces/{ws}/reviews",
            f"/api/dg/workspaces/{ws}/audit", f"/api/dg/workspaces/{ws}/ontology"]
    for path in gets:
        assert attacker.get(path).status_code == 404, path
    posts = [(f"/api/dg/workspaces/{ws}/uploads", {"files": [{"filename": "a.csv", "size": 1, "sha256": "a" * 64}]}),
             (f"/api/dg/workspaces/{ws}/files/{fid}/reprocess", None),
             (f"/api/dg/workspaces/{ws}/objects/{oid}/merge", {"other_id": oid}),
             (f"/api/dg/workspaces/{ws}/ask", {"question": "how many customers"})]
    for path, body in posts:
        assert attacker.post(path, json=body, headers=H).status_code == 404, path
    # Object ids from another workspace are not reachable through the attacker's own workspace.
    for path in (f"/api/dg/workspaces/{own}/objects/{oid}", f"/api/dg/workspaces/{own}/graph/neighbors/{oid}",
                 f"/api/dg/workspaces/{own}/datasets/{did}/rows", f"/api/dg/workspaces/{own}/files/{fid}"):
        assert attacker.get(path).status_code == 404, path
    path = attacker.get(f"/api/dg/workspaces/{own}/graph/path", params={"source": oid, "target": oid}).json()
    assert path["found"] is False
    assert attacker.post(f"/api/dg/workspaces/{own}/links", json={"source_id": oid, "target_id": oid},
                         headers=H).status_code == 404
    assert attacker.get(f"/api/dg/workspaces/{own}/search", params={"q": "acme"}).json()["objects"] == []
    assert [w["id"] for w in attacker.get("/api/dg/workspaces").json()["items"]] == [own]


def test_roles_are_enforced(dg):
    ws, fid, oid, _ = _victim(dg)
    viewer = dg.new_user("viewer@example.com")
    assert dg.client.post(f"/api/dg/workspaces/{ws}/members", json={"email": "viewer@example.com", "role": "viewer"},
                          headers=H).status_code == 200
    assert viewer.get(f"/api/dg/workspaces/{ws}/objects/{oid}").status_code == 200
    assert viewer.post(f"/api/dg/workspaces/{ws}/batches", json={}, headers=H).status_code == 403
    assert viewer.post(f"/api/dg/workspaces/{ws}/files/{fid}/reprocess", headers=H).status_code == 403
    assert viewer.delete(f"/api/dg/workspaces/{ws}", headers=H).status_code == 403
    assert viewer.get("/api/dg/admin/users").status_code == 403


def test_signed_storage_urls_cannot_be_forged(dg):
    ws = dg.workspace()
    item = dg.client.post(f"/api/dg/workspaces/{ws}/uploads", headers=H, json={"files": [
        {"filename": "a.csv", "size": 4, "sha256": "b" * 64}]}).json()["items"][0]
    url = item["upload"]["url"]
    body, sig = url.rsplit(".", 1)
    anon = TestClient(dg.app)
    assert anon.put(body + "." + ("0" * len(sig)), content=b"evil").status_code == 403
    assert anon.get(url).status_code == 403  # a PUT token cannot be used to read


def test_finalize_only_by_uploader(dg):
    ws = dg.workspace()
    editor = dg.new_user("ed@example.com")
    dg.client.post(f"/api/dg/workspaces/{ws}/members", json={"email": "ed@example.com", "role": "editor"}, headers=H)
    item = dg.client.post(f"/api/dg/workspaces/{ws}/uploads", headers=H, json={"files": [
        {"filename": "a.csv", "size": 4, "sha256": "b" * 64}]}).json()["items"][0]
    assert editor.post(f"/api/dg/workspaces/{ws}/files/{item['file_id']}/finalize", headers=H).status_code == 403


def test_logout_revokes_session_and_bad_logins_are_throttled(dg):
    c = dg.new_user("u@example.com")
    assert c.get("/api/dg/auth/me").status_code == 200
    c.post("/api/dg/auth/logout", headers=H)
    assert c.get("/api/dg/auth/me").status_code == 401
    anon = TestClient(dg.app)
    codes = [anon.post("/api/dg/auth/login", json={"email": "nobody@example.com", "password": "wrong-example-pw"},
                       headers=H).status_code for _ in range(10)]
    assert codes[:8] == [401] * 8 and codes[-1] == 429


def test_session_cookie_flags(dg):
    c = TestClient(dg.app)
    r = c.post("/api/dg/auth/login", json={"email": "admin@example.com", "password": "example-test-password"},
               headers=H)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert "dg_session" in cookie


def test_password_policy_and_signup_disabled(dg):
    r = dg.client.post("/api/dg/admin/users", json={"email": "s@example.com", "password": "short", "name": "S"},
                       headers=H)
    assert r.status_code == 422
    anon = TestClient(dg.app)
    r = anon.post("/api/dg/auth/signup", json={"email": "z@example.com", "password": "x" * 12, "name": "Z"},
                  headers=H)
    assert r.status_code == 403
