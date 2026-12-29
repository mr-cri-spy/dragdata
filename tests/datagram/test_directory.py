"""Signing in with a company account, and what the groups of the company directory give in a workspace."""
from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from urllib.parse import parse_qs, urlsplit

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from dragdata.datagram import config
from dragdata.datagram import db as T
from dragdata.datagram import directory as D

from .conftest import PASSWORD, H

ISSUER = "https://login.example.com/tenant"
FILES = [("customers.csv", b"customer_id,customer_name,region,phone\nC1,Asha,South,9820012345\nC2,Ravi,North,9820054321\n")]


class Company:
    """A small OpenID Connect provider."""

    def __init__(self, dg):
        self.dg, self.people, self.codes = dg, {}, {}
        self.change, self.userinfo, self.asked = {}, None, []

    def fetch(self, url, form=None, headers=None):
        self.asked.append(url)
        if url.endswith("/.well-known/openid-configuration"):
            return {"issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize", "token_endpoint": ISSUER + "/token",
                    "userinfo_endpoint": ISSUER + "/me"}
        if url.endswith("/me"):
            return self.userinfo or {"sub": "nobody"}
        assert headers["Authorization"] == "Basic " + base64.b64encode(b"app:s%2Fcret").decode()
        q, claims = self.codes.pop(form["code"])
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        assert challenge == q["code_challenge"] and form["redirect_uri"] == q["redirect_uri"]
        body = {"iss": ISSUER, "aud": "app", "exp": time.time() + 300, "nonce": q["nonce"], **claims, **self.change}
        return {"access_token": "t", "id_token": "e30." + base64.urlsafe_b64encode(json.dumps(body).encode()).rstrip(b"=").decode() + ".x"}

    def begin(self, client, claims, to="/app/"):
        r = client.get("/api/dg/auth/directory/start", params={"to": to}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith(ISSUER + "/authorize?")
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        assert q["redirect_uri"] == "https://datagram.example.com/api/dg/auth/directory/callback"
        self.codes["code-1"] = (q, claims)
        return q["state"]

    def visit(self, name, groups=(), client=None, **claims):
        """The page someone ends up on, and their browser."""
        c = client or TestClient(self.dg.app, base_url="https://datagram.example.com")
        state = self.begin(c, {"sub": f"id-{name}", "email": f"{name}@example.com", "name": name.title(), "groups": list(groups), **claims})
        r = c.get("/api/dg/auth/directory/callback", params={"state": state, "code": "code-1"}, follow_redirects=False)
        assert r.status_code == 303
        return r.headers["location"], c


@pytest.fixture
def co(dg_with, monkeypatch):
    dg = dg_with(oidc_issuer=ISSUER, oidc_client_id="app", oidc_client_secret="s/cret", oidc_domains=("example.com",),
                 oidc_name="Example account", public_url="https://datagram.example.com")
    c = Company(dg)
    monkeypatch.setattr(D, "fetch", c.fetch)
    D._found.clear()
    c.ws = dg.workspace()
    dg.upload(c.ws, FILES)
    c.call = lambda method, path, body=None, status=200, client=None: _call(dg, c.ws, method, path, body, status, client)
    c.type_id = next(t["id"] for t in c.call("GET", "ontology")["object_types"] if t["name"] == "Customer")
    c.rules = lambda *rules, status=200: c.call("PUT", "directory", {"rules": [
        {"directory_group": g, "role": role, **more} for g, role, more in rules]}, status)
    c.role = lambda name: next((m["role"] for m in c.call("GET", "members")["items"] if m["email"] == f"{name}@example.com"), None)
    return c


def _call(dg, ws, method, path, body, status, client):
    r = (client or dg.client).request(method, f"/api/dg/workspaces/{ws}/{path}", json=body, headers=H)
    assert r.status_code == status, r.text
    return r.json()


def test_a_group_lets_someone_in_and_leaving_it_takes_them_out(co):
    co.rules(("Sales", "viewer", {}), ("Managers", "editor", {}))
    assert co.visit("meera", ["Other"])[0] == "/app/login?problem=no_access"
    page, c = co.visit("meera", ["sales"])  # the case does not matter
    assert page == "/app/" and co.role("meera") == "viewer"
    assert c.get("/api/dg/auth/me", headers=H).json()["user"]["email"] == "meera@example.com"
    assert next(m for m in co.call("GET", "members")["items"] if m["email"] == "meera@example.com")["from_directory"]
    co.visit("meera", ["Managers"])
    assert co.role("meera") == "editor"
    co.visit("meera", ["Managers", "Sales"])
    assert co.role("meera") == "viewer"  # the first rule that fits decides
    left = []
    with pytest.MonkeyPatch.context() as m:
        m.setattr(D.own_pages, "leave", lambda conn, ws, uid: left.append(ws))
        co.visit("meera", [])
    assert co.role("meera") is None and left == [co.ws]  # their sessions on web pages end too
    co.call("GET", "overview", status=404, client=c)  # also in the browser where they were signed in


def test_a_changed_rule_works_at_once(co):
    co.rules(("Sales", "viewer", {}))
    co.visit("meera", ["Sales"])
    co.rules(("Sales", "editor", {}))
    assert co.role("meera") == "editor"
    co.rules()
    assert co.role("meera") is None
    actions = [a["action"] for a in co.call("GET", "audit")["items"]]
    assert {"workspace.directory_rules_saved", "workspace.member_set", "workspace.member_removed"} <= set(actions)


def test_a_limit_and_labels_come_with_the_group(co):
    gid = co.call("PUT", "groups", {"id": None, "name": "South", "sees": [
        {"object_type_id": co.type_id, "property": "region", "values": ["South"]}], "measures": [], "members": []})["id"]
    phones = co.call("PUT", "labels", {"id": None, "name": "Phones", "kinds": ["phone"], "properties": [], "people": []})["id"]
    co.rules(("South sales", "viewer", {"group_id": gid}), ("Callers", "viewer", {"labels": [phones]}))
    _, c = co.visit("meera", ["South sales"])
    seen = co.call("GET", "objects", client=c)["items"]
    assert [o["title"] for o in seen] == ["Asha"] and "9820012345" not in str(seen)
    _, c = co.visit("meera", ["South sales", "Callers"])
    assert "9820012345" in str(co.call("GET", "objects", client=c)["items"])
    co.visit("meera", ["South sales"])
    assert "9820012345" not in str(co.call("GET", "objects", client=c)["items"])
    co.call("DELETE", f"groups/{gid}", status=409)
    # A rule without a limit does not lift the one they have.
    co.visit("meera", ["Callers"])
    assert len(co.call("GET", "objects", client=c)["items"]) == 1


def test_a_label_no_rule_names_stays_with_the_owner(co):
    co.rules(("Sales", "viewer", {}))
    co.visit("meera", ["Sales"])
    uid = next(m["id"] for m in co.call("GET", "members")["items"] if m["email"] == "meera@example.com")
    co.call("PUT", "labels", {"id": None, "name": "Phones", "kinds": ["phone"], "properties": [], "people": [uid]})
    co.visit("meera", ["Sales"])
    assert co.call("GET", "labels")["items"][0]["people"] == [uid]


def test_a_rule_takes_back_the_label_it_gave_and_no_other(co):
    phones, regions = (co.call("PUT", "labels", {"id": None, "name": n, "kinds": [], "people": [], "properties": [
        {"object_type_id": co.type_id, "property": p}]})["id"] for n, p in (("Phones", "phone"), ("Regions", "region")))
    holds = lambda: {i["name"] for i in co.call("GET", "labels")["items"] if i["people"]}  # noqa: E731
    co.rules(("Sales", "viewer", {}), ("Callers", "viewer", {"labels": [phones]}))
    co.visit("meera", ["Sales", "Callers"])
    uid = next(m["id"] for m in co.call("GET", "members")["items"] if m["email"] == "meera@example.com")
    save = lambda lid, name, prop, people: co.call("PUT", "labels", {"id": lid, "name": name, "kinds": [], "people": people,  # noqa: E731
                                                                     "properties": [{"object_type_id": co.type_id, "property": prop}]})
    save(regions, "Regions", "region", [uid])
    assert holds() == {"Phones", "Regions"}
    save(phones, "Phones", "phone", [uid])  # saved again with the same people, it is still the rule's
    co.rules(("Sales", "viewer", {}))  # the last rule that names the label is gone
    assert holds() == {"Regions"}
    co.rules(("Sales", "viewer", {"labels": [regions]}))
    co.rules(("Sales", "viewer", {}))
    assert holds() == {"Regions"}  # an owner gave it


def test_without_the_directory_rules_only_take_away(co):
    phones = co.call("PUT", "labels", {"id": None, "name": "Phones", "kinds": ["phone"], "properties": [], "people": []})["id"]
    co.rules(("Sales", "viewer", {}))
    co.visit("meera", ["Sales", "Managers"])
    save = lambda issuer, *rules: _save(co, issuer, rules)  # noqa: E731
    for issuer in ("", "https://another.example.com"):
        save(issuer, ("Managers", "editor", [phones]), ("Sales", "viewer", []))
        assert co.role("meera") == "viewer" and co.call("GET", "labels")["items"][0]["people"] == []
    save(ISSUER, ("Managers", "editor", [phones]), ("Sales", "viewer", []))
    assert co.role("meera") == "editor" and co.call("GET", "labels")["items"][0]["people"]
    save("", ("Sales", "viewer", []))
    assert co.role("meera") == "viewer" and co.call("GET", "labels")["items"][0]["people"] == []
    save("")
    assert co.role("meera") is None


def _save(co, issuer, rules):
    with co.dg.rt.engine.begin() as conn:
        D.save_rules(conn, issuer, co.ws, [{"directory_group": g, "note": "", "role": role, "group_id": None, "labels": labels}
                                           for g, role, labels in rules], lambda *a: None)


def test_a_long_group_name_is_not_cut_into_another(co):
    co.rules(("G" * 200, "viewer", {}))
    assert co.visit("meera", ["G" * 200 + "X"])[0].endswith("no_access")
    assert co.visit("meera", ["G" * 200])[0] == "/app/"


def test_a_change_of_the_rules_waits_for_a_first_sign_in(co):
    if co.dg.rt.engine.dialect.name != "postgresql":
        pytest.skip("SQLite has one writer at a time")
    co.rules(("Sales", "viewer", {}))
    who = {"subject": "id-x", "email": "x@example.com", "name": "X", "trusted": False, "groups": ["Sales"]}
    done = []
    with co.dg.rt.engine.begin() as conn:
        D.account(conn, co.dg.settings, who, lambda *a: None)
        t = threading.Thread(target=lambda: (_save(co, ISSUER, ()), done.append(1)))
        t.start()
        t.join(1)
        assert not done
    t.join(20)
    assert done and co.role("x") is None


def test_people_added_by_hand_are_left_alone(co):
    co.rules(("Sales", "viewer", {}))
    co.visit("meera", ["Sales"])
    uid = next(m["id"] for m in co.call("GET", "members")["items"] if m["email"] == "meera@example.com")
    co.call("DELETE", f"members/{uid}", status=409)
    co.call("POST", "members", {"email": "meera@example.com", "role": "editor"})
    co.visit("meera", ["Sales"])
    assert co.role("meera") == "editor"
    co.visit("meera", [])
    assert co.role("meera") == "editor"
    co.call("DELETE", f"members/{uid}")


def test_another_persons_account_is_not_taken_over(co):
    co.dg.new_user("meera@example.com")
    assert co.visit("meera")[0].endswith("account_exists")  # the directory does not say that it checked the address
    page, c = co.visit("meera", email_verified=True)
    assert page == "/app/" and c.get("/api/dg/auth/me", headers=H).json()["user"]["email"] == "meera@example.com"
    # The same address later belongs to someone else, whom the directory knows by another id.
    assert co.visit("meera", sub="id-other", email_verified=True)[0].endswith("account_exists")
    with co.dg.rt.engine.begin() as conn:
        conn.execute(T.users.update().where(T.users.c.email == "meera@example.com").values(is_active=False))
    assert co.visit("meera", email_verified=True)[0].endswith("disabled")


@pytest.mark.parametrize("claims, problem", [
    ({"iss": "https://evil.example.com"}, "failed"), ({"aud": "another"}, "failed"), ({"aud": ["app", "x"], "azp": "x"}, "failed"),
    ({"nonce": "another"}, "failed"), ({"exp": 5}, "failed"), ({"email": "a@elsewhere.com"}, "domain"), ({"email": "a@example.com.evil.com"}, "domain"),
    ({"email_verified": False}, "domain"), ({"_claim_names": {"groups": "src1"}}, "too_many_groups")])
def test_what_is_refused(co, claims, problem):
    co.rules(("Sales", "viewer", {}))
    page, c = co.visit("meera", ["Sales"], **claims)
    assert page == f"/app/login?problem={problem}"
    assert c.get("/api/dg/auth/me", headers=H).status_code == 401 and co.role("meera") is None


def test_an_answer_belongs_to_the_browser_that_asked(co):
    co.rules(("Sales", "viewer", {}))
    a, b = (TestClient(co.dg.app, base_url="https://datagram.example.com") for _ in range(2))
    claims = {"sub": "x", "email": "x@example.com", "groups": ["Sales"]}
    state = co.begin(a, claims)
    for client, sent in ((b, state), (a, "another")):
        r = client.get("/api/dg/auth/directory/callback", params={"state": sent, "code": "code-1"}, follow_redirects=False)
        assert r.headers["location"].endswith("expired")
    r = a.get("/api/dg/auth/directory/callback", params={"state": state, "error": "access_denied"}, follow_redirects=False)
    assert r.headers["location"].endswith("cancelled")


def test_groups_can_come_from_the_second_question(co):
    co.rules(("Sales", "viewer", {}))
    co.userinfo = {"sub": "id-meera", "groups": ["Sales"]}
    c = TestClient(co.dg.app, base_url="https://datagram.example.com")
    state = co.begin(c, {"sub": "id-meera", "email": "meera@example.com"})
    c.get("/api/dg/auth/directory/callback", params={"state": state, "code": "code-1"}, follow_redirects=False)
    assert co.role("meera") == "viewer"
    co.userinfo = {"sub": "id-other", "groups": ["Sales"]}  # an answer about someone else is not used
    state = co.begin(c, {"sub": "id-ravi", "email": "ravi@example.com"})
    assert c.get("/api/dg/auth/directory/callback", params={"state": state, "code": "code-1"}, follow_redirects=False).headers["location"].endswith("no_access")


@pytest.mark.parametrize("to, page", [
    ("/app/w/ws_1/objects?q=a", "/app/w/ws_1/objects?q=a"), ("https://evil.example.com", "/app/"), ("//evil.example.com", "/app/"),
    ("/app//evil.example.com", "/app/"), ("/app/\\evil", "/app/"), ("/api/dg/x", "/app/"), ("/app/../api", "/app/"), ("/application", "/app/")])
def test_only_a_page_of_datagram_is_returned_to(to, page):
    assert D.own_page(to) == page


def test_rules_are_for_owners_and_mistakes_are_refused(co):
    co.rules(("Sales", "editor", {}))
    _, c = co.visit("meera", ["Sales"])
    co.call("GET", "directory", status=403, client=c)
    co.call("PUT", "directory", {"rules": []}, status=403, client=c)
    co.rules(("Sales", "owner", {}), status=422)
    co.rules(("Sales", "viewer", {}), ("sales", "editor", {}), status=422)
    co.rules((" ", "viewer", {}), status=422)
    co.rules(("Sales", "viewer", {"group_id": "gp_x"}), status=422)
    co.rules(("Sales", "viewer", {"labels": ["lab_x"]}), status=422)
    assert [r["role"] for r in co.call("GET", "directory")["rules"]] == ["editor"] and co.role("meera") == "editor"


def test_passwords_can_be_left_to_administrators(dg_with):
    dg = dg_with(oidc_only=True, oidc_name="Example account")
    r = dg.client.post("/api/dg/admin/users", json={"email": "ravi@example.com", "password": PASSWORD, "name": "Ravi"}, headers=H)
    assert r.status_code == 200
    r = TestClient(dg.app).post("/api/dg/auth/login", json={"email": "ravi@example.com", "password": PASSWORD}, headers=H)
    assert r.status_code == 403 and "Example account" in r.json()["detail"]


def test_nobody_signs_up_with_a_password_either(dg_with):
    for only, status in ((True, 403), (False, 200)):
        dg = dg_with(oidc_only=only, allow_signup=True)
        c = TestClient(dg.app)
        assert c.get("/api/dg/auth/config").json()["signup_enabled"] is not only
        r = c.post("/api/dg/auth/signup", json={"email": f"new{status}@example.com", "password": PASSWORD, "name": "New"}, headers=H)
        assert r.status_code == status, r.text


def test_an_account_that_is_switched_off_is_out_at_once(co):
    co.rules(("Sales", "viewer", {}))
    _, c = co.visit("meera", ["Sales"])
    users = {u["email"]: u["id"] for u in co.dg.client.get("/api/dg/admin/users").json()["items"]}
    me = co.dg.client.get("/api/dg/auth/me").json()["user"]["id"]
    switch = lambda uid, on, client=co.dg.client: client.patch(f"/api/dg/admin/users/{uid}", json={"is_active": on}, headers=H).status_code  # noqa: E731
    assert (switch(me, False), switch("usr_nobody", False), switch(me, False, c)) == (409, 404, 403)
    assert switch(users["meera@example.com"], False) == 200
    assert c.get("/api/dg/auth/me").status_code == 401 and co.visit("meera", ["Sales"])[0].endswith("problem=disabled")
    assert switch(users["meera@example.com"], True) == 200 and co.visit("meera", ["Sales"])[0] == "/app/"


def test_someone_without_a_password_cannot_use_one(co):
    co.rules(("Sales", "viewer", {}))
    co.visit("meera", ["Sales"])
    for guess in ("", "x", PASSWORD):
        r = TestClient(co.dg.app).post("/api/dg/auth/login", json={"email": "meera@example.com", "password": guess}, headers=H)
        assert r.status_code in (401, 422)


def test_a_workspace_with_rules_can_be_deleted(co):
    gid = co.call("PUT", "groups", {"id": None, "name": "South", "sees": [], "measures": [], "members": []})["id"]
    co.rules(("Sales", "viewer", {"group_id": gid}))
    co.visit("meera", ["Sales"])
    r = co.dg.client.delete(f"/api/dg/workspaces/{co.ws}", headers=H)
    assert r.status_code == 200, r.text
    with co.dg.rt.engine.connect() as conn:
        assert conn.execute(sa.select(sa.func.count()).select_from(T.directory_rules)).scalar() == 0


def test_settings_are_complete_or_refused(monkeypatch):
    for k in ("CLIENT_ID", "CLIENT_SECRET", "DOMAINS"):
        monkeypatch.delenv(f"DATAGRAM_OIDC_{k}", raising=False)
    monkeypatch.setenv("DATAGRAM_PUBLIC_URL", "https://datagram.example.com")
    assert config.load_settings().oidc_issuer == ""
    monkeypatch.setenv("DATAGRAM_OIDC_ISSUER", ISSUER + "/")
    with pytest.raises(ValueError, match="CLIENT_ID, DATAGRAM_OIDC_CLIENT_SECRET, DATAGRAM_OIDC_DOMAINS"):
        config.load_settings()
    monkeypatch.setenv("DATAGRAM_OIDC_CLIENT_ID", "app")
    monkeypatch.setenv("DATAGRAM_OIDC_CLIENT_SECRET", "s")
    monkeypatch.setenv("DATAGRAM_OIDC_DOMAINS", "Example.com, @example.org")
    s = config.load_settings()
    assert (s.oidc_issuer, s.oidc_domains, s.oidc_trust_email) == (ISSUER, ("example.com", "example.org"), False)
    assert "secret='s'" not in repr(s)
    monkeypatch.setenv("DATAGRAM_OIDC_ISSUER", "http://login.example.com")
    with pytest.raises(ValueError, match="https"):
        config.load_settings()


def test_a_private_google_account_with_a_company_address_is_refused(dg_with):
    dg = dg_with(oidc_issuer=D.GOOGLE, oidc_client_id="app", oidc_domains=("example.com",), public_url="https://datagram.example.com")
    flow = {"state": "s", "nonce": "n", "verifier": "v", "until": time.time() + 60, "to": "/app/"}
    for hd, ok in ((None, False), ("other.com", False), ("example.com", True)):
        body = {"iss": D.GOOGLE, "aud": "app", "exp": time.time() + 60, "nonce": "n", "sub": "1", "email": "a@example.com",
                "email_verified": True, **({"hd": hd} if hd else {})}
        D._found[D.GOOGLE] = (time.monotonic(), {"token_endpoint": "https://oauth2.example.com/token"})
        token = "e30." + base64.urlsafe_b64encode(json.dumps(body).encode()).decode() + ".x"
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(D, "fetch", lambda *a, **k: {"id_token": token})
            if ok:
                who, _ = D.finish(dg.settings, D._seal(dg.settings, flow), "s", "c")
                assert who["trusted"] and who["groups"] == []
            else:
                with pytest.raises(D.DirectoryError, match="domain"):
                    D.finish(dg.settings, D._seal(dg.settings, flow), "s", "c")
    D._found.clear()
