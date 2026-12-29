"""Authentication, authorization and cross-tenant isolation."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dragdata.datagram import db as T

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


def _sign_in(dg, password, email="u@example.com"):
    c = TestClient(dg.app)
    return c, c.post("/api/dg/auth/login", json={"email": email, "password": password}, headers=H).status_code


def test_someone_changes_their_own_password(dg):
    here = dg.new_user("u@example.com")
    old, new = "example-test-password", "another-example-password"
    other, code = _sign_in(dg, old)
    assert code == 200

    def change(current, to, headers=H):
        return here.post("/api/dg/auth/password", json={"current": current, "new": to}, headers=headers)
    assert change("not-the-password", new).status_code == 403 and change(old, "short").status_code == 422
    assert change(old, old).status_code == 422 and change(old, new, {}).status_code == 403
    assert other.get("/api/dg/auth/me").json()["user"]["has_password"], "nothing was changed yet"
    assert change(old, new).json() == {"ok": True, "others_signed_out": 1}
    assert here.get("/api/dg/auth/me").status_code == 200 and other.get("/api/dg/auth/me").status_code == 401
    assert _sign_in(dg, old)[1] == 401 and _sign_in(dg, new)[1] == 200
    assert _sign_in(dg, old, "admin@example.com")[1] == 200, "someone else keeps theirs"
    assert TestClient(dg.app).post("/api/dg/auth/password", json={"current": new, "new": old}, headers=H).status_code == 401


def test_a_sign_in_that_checked_the_old_password_does_not_outlive_it(dg, monkeypatch):
    from dragdata.datagram import api
    here, real = dg.new_user("u@example.com"), api.verify_password
    old, new = "example-test-password", "another-example-password"

    def slow(password, stored):
        ok = real(password, stored)
        monkeypatch.setattr(api, "verify_password", real)
        assert here.post("/api/dg/auth/password", json={"current": old, "new": new}, headers=H).status_code == 200
        return ok
    monkeypatch.setattr(api, "verify_password", slow)
    late, code = _sign_in(dg, old)
    assert code == 401 and late.get("/api/dg/auth/me").status_code == 401
    assert _sign_in(dg, new)[1] == 200


def test_guesses_of_the_current_password_are_limited(dg):
    c = dg.new_user("u@example.com")
    codes = [c.post("/api/dg/auth/password", json={"current": f"wrong-guess-{i}", "new": "another-example-password"}, headers=H).status_code for i in range(9)]
    assert codes == [403] * 8 + [429]


def test_a_company_account_has_no_password_to_change(dg):
    c = dg.new_user("u@example.com")
    with dg.rt.engine.begin() as conn:
        conn.execute(T.users.update().where(T.users.c.email == "u@example.com").values(password_hash=""))
    assert c.get("/api/dg/auth/me").json()["user"]["has_password"] is False
    assert c.post("/api/dg/auth/password", json={"current": "", "new": "another-example-password"}, headers=H).status_code == 409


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


def test_two_sign_ins_at_once_do_not_wait_for_each_other(dg, monkeypatch):
    if dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("SQLite writes one after the other")
    import threading

    from dragdata.datagram import api
    real, both = api.create_session, threading.Barrier(2)

    def slow(*args):
        try:  # with a shared lock both would get here, and then wait for each other
            both.wait(1)
        except threading.BrokenBarrierError:
            pass
        return real(*args)
    monkeypatch.setattr(api, "create_session", slow)
    out = []

    def sign_in():
        r = TestClient(dg.app).post("/api/dg/auth/login", json={"email": "admin@example.com", "password": "example-test-password"}, headers=H)
        out.append(r.status_code)
    both_of_them = [threading.Thread(target=sign_in) for _ in range(2)]
    for t in both_of_them:
        t.start()
    for t in both_of_them:
        t.join()
    assert out == [200, 200]
